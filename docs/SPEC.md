# Specyfikacja Systemu: Agent Zamówień Zakupowych (PO Assistant)

## 1. Architektura i przepływ (Human-in-the-Loop)
System działa cyklicznie (Task Scheduler), pobiera zagregowane dane z jednego wybranego magazynu (Read-Only) i generuje lokalny interaktywny raport HTML oraz powiadomienie e-mail. W Alfie v1 decyzja i ilość pozostają po stronie pracownika; dla danych Navireo LLM pisze tylko uzasadnienia (w paczkach po 25 pozycji); ilości i priorytetów nie zmienia.

## 2. Źródło danych (`query.sql` / widok ERP)
Oczekiwane kolumny z widoku SQL:
`sku`, `product_name`, `category` (`caloroczny`, `zima`, `wiosna_ogrod`, `lato_upaly`, `wielkanoc`), `supplier_name`, `current_stock`, `sales_14d`, `sales_30d`, `sales_365d`, `sales_yoy_window`, `last_purchase_price`, `regular_sale_price`, `avg_sale_price_14d`, `margin_14d_pct`, `margin_365d_pct`, `pack_size` (szt. w kartonie, domyślnie 1), `lead_time_days`, `supplier_min_order_value`.

## 3. Logika deterministyczna vs AI
### Warstwa deterministyczna (Python/Pandas):
- **Rotacja i próg:** `planning_velocity = max(sales_30d / 30, sales_365d / 365)`. Kandydat tylko gdy stan jest poniżej `Min = planning_velocity × lead_time_days × SAFETY_MULTIPLIER` (domyślnie 1,5). Pokrycie zapasu i ryzyko braku przed dostawą liczymy z tego samego tempa.
- **Kalibracja:** `Max = Min + planning_velocity × ORDER_CYCLE_DAYS` (domyślnie 7 dni). `REPLENISHMENT_MODE=legacy` uzupełnia do Min, `min_max` do Max. Domyślny `compare` zachowuje koszyk legacy i porównuje go w HTML z wariantem D7 dla tych samych widocznych pozycji.
- **Zamówienia ERP:** ZD nie zmienia ilości ani priorytetu. Raport pokazuje wyłącznie datę ostatniego ZD jako informację; obecność ZD nie potwierdza ilości w drodze, a brak ZD nie wyklucza zamówienia poza systemem.
- **Alarmy i edycja:** HTML pokazuje ryzyko braku przed dostawą, oznacza czas dostawy jako potwierdzony z ERP albo założony i pozwala pracownikowi zmienić ilość. Ilość netto i suma dotyczą bieżącego, przefiltrowanego widoku.
- **Opakowania i MOQ:** Navireo nie dostarcza w obecnym mapowaniu potwierdzonych wartości opakowań ani minimum dostawcy. Alfa ich nie prezentuje jako danych ERP; pracownik sam zaokrągla ilość do kartonu.
- **Cena zakupu:** cena `<= 0,01 zł` otrzymuje ostrzeżenie o możliwym gratisie lub niepewnej cenie. Marża roczna jest niedostępna, więc raport nie wykrywa promocji na podstawie marży.

### Warstwa AI (`LangGraph` – `analyst_agent_node` + `verifier_loop_node`):
- W Alfie v1 decyzje Navireo są deterministyczne i lokalne; LLM nie steruje ilością ani priorytetem zakupowym. Jeśli jest skonfigurowany, otrzymuje nazwy produktów i dokładne metryki, w tym ceny i stany, również przy `--dry-run`. Osobne pola z kodem ERP i dostawcą nie są wysyłane, lecz mogą występować w nazwie produktu. Numer pozycji w zapytaniu jest tymczasowy. Wysyłka danych handlowych wymaga uzgodnienia z firmą; dane nie są anonimowe.
- **Marża i gazetki (priorytet nad ceną):** Porównanie `margin_14d_pct` z `margin_365d_pct` wymaga obu pomiarów. Obecny odczyt Navireo nie dostarcza marży rocznej: pokazujemy brak danych i nie wnioskujemy o promocji z marży.
- **Sezonowość i pogoda:** Uwzględnienie ruchomej Wielkanocy (marzec vs kwiecień), sprzedaży YoY oraz prognozy/sezonu pogodowego jako sygnału ostrzegawczego dla kategorii sezonowych.
- **Pętla weryfikacyjna (`verifier_loop_node`):** Sprawdza reguły biznesowe (np. czy zamówienie nie przekracza limitu lub nie dubluje towaru po promocji) i w razie potrzeby cofa do poprawy przez analityka (max 1 pętla).

## 4. Outputy i anty-spam
- **Limit alfy:** raport zawiera domyślnie najwyżej 100 kandydatów (`MAX_LLM_CANDIDATES`). Bez `--preview` są to pierwsze pozycje, niekoniecznie najpilniejsze; raport oznaczany jest jako próbka, gdy kandydatów jest więcej niż limit. Przed pełnym wdrożeniem zapewnić przetworzenie wszystkich kandydatów.
- **Anty-spam (`state.db`):** Zapis każdego uruchomienia (`run_date`, `sku`, `qty`, `status`). Blokada ponownej wysyłki maila tego samego dnia (chyba że flaga `--force`).
- **Lokalna historia (`data/orders.db`):** `--save-order-history` zapisuje identyfikatory i ilości wierszy ZD/PZ z bieżącego odczytu, również przy `--dry-run`, bez oznaczania wysyłki. Ponowny odczyt aktualizuje wiersz zamiast dublować ilości. Historia jest pomocnicza; raport wymaga świeżego odczytu ERP i nie traktuje starych wpisów jako otwartych zamówień.
- **Interaktywny HTML (`output/zamowienie_<magazyn>_YYYY-MM-DD.html`):** Zero zewnętrznych CDN (działa offline w sieci lokalnej). Widoczny magazyn, filtry dostawcy i tekstu, wykluczanie pozycji, edycja ilości i przeliczenie wartości netto, przycisk **Drukuj / PDF** (`@media print` A4) oraz **Pobierz CSV**. Grupy i cechy pozostają nieaktywne do weryfikacji schematu Navireo.
- **E-mail (SMTP):** Podsumowanie z linkiem do pliku HTML i załącznikiem `.xlsx` (zakładki per dostawca).