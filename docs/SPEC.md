# Specyfikacja Systemu: Agent Zamówień Zakupowych (PO Assistant)

## 1. Architektura i przepływ (Human-in-the-Loop)
System działa cyklicznie (Task Scheduler), pobiera zagregowane dane z ERP (Read-Only), filtruje braki, analizuje anomalie przez LLM (LangGraph) i generuje samodzielny interaktywny plik HTML (podlinkowany w ERP) + powiadomienie e-mail. Kupiec ręcznie zatwierdza i koryguje ilości.

## 2. Źródło danych (`query.sql` / widok ERP)
Oczekiwane kolumny z widoku SQL:
`sku`, `product_name`, `category` (`caloroczny`, `zima`, `wiosna_ogrod`, `lato_upaly`, `wielkanoc`), `supplier_name`, `current_stock`, `sales_14d`, `sales_30d`, `sales_365d`, `sales_yoy_window`, `last_purchase_price`, `regular_sale_price`, `avg_sale_price_14d`, `margin_14d_pct`, `margin_365d_pct`, `pack_size` (szt. w kartonie, domyślnie 1), `lead_time_days`, `supplier_min_order_value`.

## 3. Logika deterministyczna vs AI
### Warstwa deterministyczna (Python/Pandas):
- **Rotacja i próg:** `planning_velocity = max(sales_30d / 30, sales_365d / 365)`. Kandydat tylko gdy stan jest poniżej `Min = planning_velocity × lead_time_days × SAFETY_MULTIPLIER` (domyślnie 1,5). Pokrycie zapasu i ryzyko braku przed dostawą liczymy z tego samego tempa.
- **Kalibracja:** `Max = Min + planning_velocity × ORDER_CYCLE_DAYS` (domyślnie 14 dni). `REPLENISHMENT_MODE=legacy` uzupełnia do Min, `min_max` do Max. Domyślny `compare` pozostawia koszyk jak w `legacy` i w HTML porównuje jego wartość z Min–Max dla tych samych zaznaczonych pozycji. Obie ilości zaokrąglamy do pełnych opakowań.
- **Ochrona przed ponownym zakupem:** dla braków z dodatnią ilością na ZD z ostatnich 90 dni (łącznie z dziś, bez przecen i statusu 2) proponujemy zero i pokazujemy je osobno do weryfikacji. Suma ZD to historia, nie potwierdzona ilość w drodze. Późniejsze PZ tego samego towaru od tego samego dostawcy jest poszlaką, a nie rozliczeniem ZD. Nie dodajemy go ponownie do stanu. Wcześniejsza rekomendacja nie jest zamówieniem; flaga 48 h pozostaje tylko w symulacji.
- **Alarmy:** na górze HTML pokazujemy ryzyko braku przed dostawą oraz pozycje z ZD. Gdy wiek ostatniego ZD przekroczy czas dostawy + `ORDER_GRACE_DAYS` (domyślnie 7), sygnalizujemy potrzebę kontroli. Nie zmienia to historii ani ochrony w żadnym wariancie.
- **Opakowania zbiorcze (`pack_size`):** Każdą sugerowaną liczbę sztuk zaokrąglamy w górę do pełnej wielokrotności `pack_size`. Prezentujemy liczbę kartonów i sumę sztuk.
- **Minimum logistyczne (`supplier_min_order_value`):** Sumujemy wartość zamówienia per dostawca i flagujemy status osiągnięcia progu MOQ. Przy różnych minimach wśród kandydatów danego dostawcy stosujemy najwyższe.

### Warstwa AI (`LangGraph` – `analyst_agent_node` + `verifier_loop_node`):
- W raporcie Navireo model ocenia anonimowe przypadki (rodzaj towaru, pokrycie dostawy, trend), bez identyfikatorów i wartości handlowych. Może zasugerować wstrzymanie, ale nie zwiększyć zapotrzebowania ani przywrócić pozycji z ZD. Liczby, powiązania z towarami i kontrola ZD pozostają lokalne. Poniższe porównania wymagają rzeczywistych danych historycznych; brakujących wartości nie traktujemy jako pomiarów.
- **Marża i gazetki (priorytet nad ceną):** Porównanie `margin_14d_pct` z `margin_365d_pct` wymaga obu pomiarów. Obecny odczyt Navireo nie dostarcza marży rocznej: pokazujemy brak danych i nie wnioskujemy o promocji z marży.
- **Sezonowość i pogoda:** Uwzględnienie ruchomej Wielkanocy (marzec vs kwiecień), sprzedaży YoY oraz prognozy/sezonu pogodowego jako sygnału ostrzegawczego dla kategorii sezonowych.
- **Pętla weryfikacyjna (`verifier_loop_node`):** Sprawdza reguły biznesowe (np. czy zamówienie nie przekracza limitu lub nie dubluje towaru po promocji) i w razie potrzeby cofa do poprawy przez analityka (max 1 pętla).

## 4. Outputy i anty-spam
- **Anty-spam (`state.db`):** Zapis każdego uruchomienia (`run_date`, `sku`, `qty`, `status`). Blokada ponownej wysyłki maila tego samego dnia (chyba że flaga `--force`).
- **Lokalna historia (`data/orders.db`):** `--save-order-history` zapisuje identyfikatory i ilości wierszy ZD/PZ z bieżącego odczytu, również przy `--dry-run`, bez oznaczania wysyłki. Ponowny odczyt aktualizuje wiersz zamiast dublować ilości. Historia jest pomocnicza; raport wymaga świeżego odczytu ERP i nie traktuje starych wpisów jako otwartych zamówień.
- **Interaktywny HTML (`output/zamowienie_YYYY-MM-DD.html`):** Zero zewnętrznych CDN (działa offline w sieci lokalnej). Grupowanie po dostawcach, pasek postępu do minimum logistycznego, edycja liczby kartonów/sztuk na żywo (JS), checkboxy wykluczeń, przycisk **Drukuj / PDF** (`@media print` A4) oraz **Pobierz CSV**.
- **E-mail (SMTP):** Podsumowanie z linkiem do pliku HTML i załącznikiem `.xlsx` (zakładki per dostawca).