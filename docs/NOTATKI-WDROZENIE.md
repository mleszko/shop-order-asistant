# Notatki wdrożeniowe — raport zakupowy

## Zasady bezpieczeństwa

- **Nigdy nie zmieniamy niczego w ERP.** Wyłącznie `SELECT` w zatwierdzonej bazie; żadnych procedur, tabel tymczasowych, zmian uprawnień ani zapisów zamówień.
- Warunek wdrożenia: administrator potwierdza bazę źródłową i efektywne uprawnienia dedykowanego konta tylko do odczytu. Nie używać kont administracyjnych ani próbnych zapisów do sprawdzania uprawnień.
- Dane połączenia, zatwierdzoną nazwę bazy i symbol magazynu konfigurować wyłącznie lokalnie. Baza z połączenia musi być zgodna z `ERP_ALLOWED_DATABASE`; symbol `ERP_WAREHOUSE` jest parametrem zapytań.
- Uzgodnić bezpieczny transport SQL. Szyfrowany VPN nie oznacza szyfrowania sesji SQL.
- Nie dodawać do Git wyników ERP, historii zamówień, raportów, danych dostępowych ani prywatnych notatek.

## Otwarte kwestie biznesowe

- [ ] Uzgodnić sposób potwierdzania, częściowej realizacji i zamykania zamówień oraz powiązania ZD z PZ/FZ.
- [ ] Potwierdzić jednostki zakupowe, wielkości opakowań, minima i czasy dostaw. Przed pełnym przebiegiem ocenić próbkę i ryzyko pominięcia towarów przyjętych od ostatniego ZD.
- [ ] Ustalić okres ochronny i obsługę zamówień starszych niż 90 dni oraz spoza wybranego magazynu.
- [ ] Później: „Nie proponuj przez … dni” dla kupca, z datą wygaśnięcia w lokalnej bazie, niezależnie od ZD i historii wysyłki raportu.
- [ ] Ustalić retencję i zabezpieczenia lokalnej historii ZD/PZ oraz raportów.

## Uruchomienie próbki

Ustawić lokalnie adres serwera, `DB_NAME`, `ERP_ALLOWED_DATABASE`, `ERP_WAREHOUSE`, `SQL_USER`, `SQL_PASS` i `OPENROUTER_API_KEY`. Z katalogu projektu:

```sh
python main.py --dry-run --preview --save-order-history
```

Próbka celowo zawiera pozycje z wcześniejszymi ZD oraz bez nich. Nie służy do ekstrapolowania wartości całego zakupu. Raport pozostaje lokalny; opcja `--save-order-history` zapisuje wyłącznie do lokalnej bazy aplikacji.
