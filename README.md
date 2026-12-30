# PO Assistant

Moduł wspomagający zamówienia zakupowe. Pobiera dane ze wskazanego magazynu ERP, ocenia rotację i stan zapasów, a następnie tworzy interaktywny raport HTML oraz skoroszyt Excel.

Decyzje zakupowe pozostają po stronie użytkownika: system nie składa zamówień automatycznie.

> **Ograniczenie alfy:** raport obejmuje domyślnie najwyżej 100 kandydatów (`MAX_LLM_CANDIDATES`).
> To nie jest pełna lista zakupów: bez `--preview` wybierane są pierwsze pozycje, niekoniecznie najpilniejsze.
> Przed wdrożeniem pełnego raportu trzeba zapewnić obsługę wszystkich pozycji, a nie tylko zwiększyć limit LLM.

## Najważniejsze możliwości

- Tryb ERP i tryb demonstracyjny z danymi syntetycznymi.
- Analiza rotacji 14, 30 i 365 dni.
- Uwzględnienie czasu dostawy i progu bezpieczeństwa.
- Zaokrąglanie ilości do wielokrotności opakowania zbiorczego.
- Raporty per dostawca z możliwością filtrowania i edycji ilości.
- Eksport zmienionego raportu do CSV i PDF/drukowanie.
- Opcjonalne powiadomienie SMTP.
- Lokalna blokada powtarzania wysyłki i historia ZD/PZ.

## Instalacja

Wymagany Python 3.10 lub nowszy:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

W systemie Windows:

```powershell
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Konfigurację uzupełnij lokalnie w `.env`. Plik nie powinien trafiać do repozytorium.

## Uruchomienie

Tryb demo bez ERP i poczty:

```bash
python main.py --mock --dry-run
```

Tryb ERP z kontrolowanym wydrukiem wyników:

```bash
python main.py --warehouse <SYMBOL_MAGAZYNU> --dry-run
```

Pełne uruchomienie z wysyłką e-mail:

```bash
python main.py --warehouse <SYMBOL_MAGAZYNU>
```

Jeżeli `ERP_WAREHOUSE` jest skonfigurowane w `.env`, parametr `--warehouse` jest opcjonalny.

### Przydatne opcje

```text
--mock                   Dane syntetyczne
--dry-run                Bez wysyłki i zapisu rekomendacji
--preview                Ograniczona próbka; tylko z --dry-run
--force                  Pominięcie dziennej blokady wysyłki
--warehouse SYMBOL       Symbol magazynu
--supplier NAZWA         Filtr dokładnej nazwy dostawcy
--save-order-history     Zapis lokalnej historii ZD/PZ
--model NAZWA            Nadpisanie modelu LLM
--reasoning-effort POZIOM  none | low | medium | high
```

## Testy

```bash
pytest
```

## Dane i bezpieczeństwo

- Integracja ERP może używać wyłącznie dedykowanego konta do odczytu.
- `.env`, bazę `data/*.db`, raporty i wydruki traktuj jako lokalne artefakty robocze.
- Nie dodawaj do repozytorium produktów, dostawców, stanów magazynowych ani poświadczeń.
- Gdy skonfigurowano LLM, aplikacja wysyła nazwy produktów i dokładne metryki, m.in. stany, sprzedaż i ceny zakupu, również przy `--dry-run`. Osobne pola z kodem ERP i nazwą dostawcy nie są wysyłane, ale mogą występować w nazwie produktu.
- Wysyłkę danych handlowych należy uzgodnić z firmą. Dane wysyłane do LLM nie są anonimowe.

Więcej informacji o architekturze i wymaganiach:

- [Wymagania](REQUIREMENTS.md)
- [Specyfikacja](docs/SPEC.md)
- [Zgodność z dokumentacją repozytorium](../README.md)
