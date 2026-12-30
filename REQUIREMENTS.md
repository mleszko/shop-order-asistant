# Wymagania Systemowe: Agent Wspomagania Zamówień Zakupowych (PO Assistant)

## 1. Cel i zakres projektu
Budowa lokalnego systemu wspomagającego podejmowanie decyzji zakupowych (generowanie propozycji zamówień do dostawców) dla hurtowni i sieci sklepów detalicznych (3 sklepy + hurtownia: dywany, artykuły domowe, ogrodowe i sezonowe).

* **Model działania (Human-in-the-Loop):** System nie składa zamówień automatycznie. Generuje gotowe propozycje z uzasadnieniem, które kupiec przegląda, koryguje i zatwierdza.
* **Środowisko i bezpieczeństwo:** Uruchamiany cyklicznie na lokalnym serwerze Windows (Harmonogram Zadań Windows). Dostęp do bazy ERP **wyłącznie w trybie Read-Only (`SELECT`)**. Do zewnętrznego API LLM trafiają nazwy produktów oraz dokładne metryki. Osobne pola z kodem ERP i dostawcą nie są wysyłane, ale mogą występować w nazwie produktu. Wysyłkę danych handlowych należy uzgodnić z firmą.
* **Iteracyjność:** Etap 1 (MVP) działa bez ingerencji w kod/bazę ERP – generuje samodzielny interaktywny plik HTML (możliwy do podlinkowania z ERP) oraz powiadomienie e-mail.

---

## 2. Reguły biznesowe i logika domenowa

### A. Brak danych o towarze „w drodze”
* System ERP nie zawiera pełnej informacji o otwartych zamówieniach (część zamówień składana jest poza systemem).
* **Wymaganie:** System **nie może** automatycznie blokować pozycji na podstawie pola `on_order_qty`. Każda propozycja musi zawierać wyraźny komunikat/checkbox dla kupca do ręcznej weryfikacji, czy towar nie został już zamówiony poza ERP.

### B. Marża i wykrywanie promocji gazetkowych (priorytet nad średnią ceną)
* Cena zakupu u dostawcy często pozostaje stała, natomiast firma prowadzi agresywne akcje promocyjne (np. gazetkowe) na minimalnej marży.
* Wysoka sprzedaż w ostatnich 14–30 dniach wywołana niską marżą nie oznacza trwałego wzrostu popytu – po zakończeniu gazetki i powrocie do ceny regularnej rotacja gwałtownie spadnie.
* **Wymaganie:** Agent musi porównywać **bieżącą marżę procentową (`margin_14d`, `margin_30d`)** z **historyczną marżą bazową (`margin_365d`)** oraz sprawdzać zmianę ceny zakupu. Jeśli skok sprzedaży wynika ze ścięcia marży, agent powinien zredukować lub wstrzymać zamówienie i oznaczyć pozycję ostrzeżeniem (np. *„Pik z promocji gazetkowej – marża 4% vs 28% bazowej”*).

### C. Opakowania zbiorcze (sposób pakowania)
* Towar sprzedawany jest na sztuki, ale u dostawców zamawiany w **opakowaniach zbiorczych** (np. karton po 6 szt.).
* **Wymaganie:** Rekomendowane ilości muszą być zaokrąglane do pełnych wielokrotności opakowania zbiorczego (`pack_size`). Interfejs musi wyświetlać zarówno **liczbę opakowań zbiorczych (kartonów)**, jak i **łączną liczbę sztuk**.

### D. Minimum logistyczne dostawcy (MOQ)
* Dostawcy narzucają minima logistyczne (wartościowe w PLN lub ilościowe/paletowe).
* **Wymaganie:** System agreguje propozycje per dostawca i weryfikuje spełnienie minimum logistycznego. Jeśli zamówienie nie osiąga progu:
  * oznacza dostawcę statusem *„Poniżej minimum logistycznego (brakuje X zł)”*,
  * opcjonalnie sugeruje pozycje dopełniające od tego dostawcy (produkty o stabilnej rotacji i wysokiej marży).

### E. Sezonowość i święta ruchome
* Szczyty sprzedażowe przesuwają się w zależności od kalendarza (szczególnie **Wielkanoc**, która wypada w marcu lub kwietniu i generuje zupełnie inną dynamikę popytu).
* **Wymaganie:** Model musi uwzględniać kalendarz świąt ruchomych oraz porównywać sprzedaż z analogicznym oknem sezonowym z poprzedniego roku (YoY), biorąc pod uwagę czas dostawy (`lead_time_days`).

### F. Kontekst pogodowy (dla kategorii sezonowych)
* Pogoda silnie napędza wybrane kategorie:
  * *Zima:* artykuły zimowe przy temperaturach poniżej 0°C i opadach śniegu.
  * *Wiosna / Wielkanoc:* kwietniowa, ciepła Wielkanoc generuje znacznie wyższą sprzedaż niż zimna marcowa; artykuły ogrodowe ruszają wraz z ociepleniem.
  * *Lato:* gwałtowne skoki sprzedaży basenów, akcesoriów plażowych i wentylatorów w trakcie fal upałów.
* **Wymaganie:** Ze względu na ograniczoną trafność prognoz długoterminowych i konieczność wcześniejszego zatowarowania, dane pogodowe (prognoza 7–14 dni + sezonowe anomalie temperatur) mają działać jako **sygnał wspomagający / flaga ryzyka** dla produktów oznaczonych jako sezonowe, a nie twardy blokujący warunek.

---

## 3. Wymagany wsad danych z ERP (Widok SQL / `query.sql`)

Widok lub zapytanie `SELECT` przygotowane przez IT po stronie ERP powinno zwracać następujące kolumny:

| Kolumna | Opis |
| :--- | :--- |
| `sku` | Unikalny indeks / kod towaru |
| `product_name` | Nazwa towaru |
| `category` | Kategoria / flaga sezonowości (np. `caloroczny`, `zima`, `wiosna_ogrod`, `lato_upaly`, `wielkanoc`) |
| `supplier_name` | Nazwa dostawcy |
| `current_stock` | Aktualny stan magazynowy (łączny lub z podziałem na magazyny) |
| `sales_14d` | Sprzedaż ilościowa z ostatnich 14 dni |
| `sales_30d` | Sprzedaż ilościowa z ostatnich 30 dni |
| `sales_365d` | Sprzedaż ilościowa z ostatnich 365 dni |
| `sales_yoy_window` | Sprzedaż z analogicznego okresu (np. +30 dni) w poprzednim roku |
| `last_purchase_price` | Ostatnia cena zakupu netto |
| `regular_sale_price` | Regularna cena sprzedaży netto |
| `avg_sale_price_14d` | Średnia cena sprzedaży netto z ostatnich 14 dni |
| `margin_14d_pct` | Średnia marża procentowa z ostatnich 14 dni |
| `margin_365d_pct` | Średnia marża procentowa z ostatnich 365 dni |
| `pack_size` | Liczba sztuk w opakowaniu zbiorczym / kartonie (domyślnie `1`) |
| `lead_time_days` | Standardowy czas dostawy od dostawcy (w dniach) |
| `supplier_min_order_value` | Minimum logistyczne dostawcy (wartość netto w PLN) |

---

## 4. Architektura techniczna

### A. Silnik agentowy (LangGraph)
Przepływ oparty na `StateGraph` (łatwa rozbudowa o kolejne nody, customowych agentów i pętle weryfikacyjne):
1. **`deterministic_filter_node`**: Oblicza tempo rotacji, filtruje braki magazynowe względem `lead_time_days`, przelicza sztuki na pełne kartony (`pack_size`) i sumuje wartość koszyka per dostawca.
2. **`analyst_agent_node` (LLM)**: Analizuje marżę (`margin_14d_pct` vs `margin_365d_pct`), flaguje promocje gazetkowe, uwzględnia kalendarz świąt ruchomych i sygnały pogodowe, a następnie generuje krótkie uzasadnienie po polsku dla każdej pozycji.
3. **`verifier_loop_node` (Pętla weryfikacyjna)**: Sprawdza spójność biznesową (np. niedomknięte `supplier_min_order_value`, zbyt wysokie zamówienie na towar po promocji niskomarżowej) – może cofnąć propozycję do poprawy przez analityka lub dodać ostrzeżenie dla kupca.
4. *Punkty rozszerzeń (przyszłość):* Możliwość dopięcia noda pobierającego prognozę pogody (API), noda analizy zalegania/zwrotów oraz noda optymalizacji zatowarowania pod minimum logistyczne.

### B. Warstwa danych pod przyszły czat (Text-to-SQL)
* Repozytorium zapytań (`erp_repository.py`) odseparowane od logiki agentów i opisane metadanymi schematu.
* Docelowo metody te zostaną udostępnione jako narzędzia (`tools`) dla agenta konwersacyjnego umożliwiającego zadawanie pytań o stany, marże i sprzedaż w języku naturalnym.

### C. Interfejs wyjściowy (Outputy)
1. **Interaktywny raport HTML (`output/zamowienie_YYYY-MM-DD.html`):**
   * Samodzielny plik (embedded CSS/JS, brak zewnętrznych bibliotek CDN – działa w sieci lokalnej i po podlinkowaniu bezpośrednio z ERP).
   * Grupowanie po dostawcach wraz z paskiem postępu do **minimum logistycznego**.
   * Widok: stan obecny, sprzedaż 14d/30d/365d, marża 14d vs 365d, liczba kartonów (`pack_size`), suma sztuk, wartość netto, uzasadnienie AI.
   * Interaktywność: edycja liczby kartonów/sztuk na żywo z przeliczaniem sum, odznaczanie pozycji (np. już zamówionych poza ERP), przycisk **„Drukuj / Zapisz PDF”** (`@media print` pod A4) oraz **„Eksportuj zmieniony CSV”**.
2. **Powiadomienie E-mail (SMTP):**
   * Wysyłka podsumowania do kupca z linkiem do pliku HTML na dysku sieciowym oraz załącznikiem `.xlsx` (zakładki per dostawca).
3. **Tryby uruchomienia:**
   * `--mock`: generowanie realistycznych danych testowych (w tym przypadków brzegowych: promocja gazetkowa, opakowania po 6 szt., niedomknięte minimum dostawcy).
   * `--dry-run`: zapis plików lokalnie w `/output` bez wysyłki maili.