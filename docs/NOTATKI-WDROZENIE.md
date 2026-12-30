# Notatki wdrożeniowe — raport zakupowy

## Zasady bezpieczeństwa

- **Nigdy nie zmieniamy niczego w ERP.** Wyłącznie `SELECT` w zatwierdzonej bazie; żadnych procedur, tabel tymczasowych, zmian uprawnień ani zapisów zamówień.
- Warunek wdrożenia: administrator potwierdza bazę źródłową i efektywne uprawnienia dedykowanego konta tylko do odczytu. Nie używać kont administracyjnych ani próbnych zapisów do sprawdzania uprawnień.
- Dane połączenia, zatwierdzoną nazwę bazy i symbol magazynu konfigurować wyłącznie lokalnie. Baza z połączenia musi być zgodna z `ERP_ALLOWED_DATABASE`; symbol `ERP_WAREHOUSE` jest parametrem zapytań.
- Uzgodnić bezpieczny transport SQL. Szyfrowany VPN nie oznacza szyfrowania sesji SQL.
- Nie dodawać do Git wyników ERP, historii zamówień, raportów, danych dostępowych ani prywatnych notatek.

## Otwarte kwestie biznesowe

- [ ] Uzgodnić sposób potwierdzania, częściowej realizacji i zamykania zamówień oraz powiązania ZD z PZ/FZ.
- [ ] Potwierdzić jednostki zakupowe, wielkości opakowań i czasy dostaw. Do tego czasu raport oznacza niepotwierdzony termin i nie wymusza wielkości kartonu.
- [ ] Zweryfikować listę magazynów, grup i cech w Navireo; uruchamiać raport osobno dla zatwierdzonego magazynu.
- [ ] Traktować datę ZD jako informację, nie jako saldo w drodze; uzgodnić później, czy i jak ERP pozwala wiarygodnie wyliczyć otwarte ilości.
- [ ] Później: „Nie proponuj przez … dni” dla kupca, z datą wygaśnięcia w lokalnej bazie, niezależnie od ZD i historii wysyłki raportu.
- [ ] Ustalić retencję i zabezpieczenia lokalnej historii ZD/PZ oraz raportów.
- [ ] Przed pełnym wdrożeniem usunąć ograniczenie raportu do domyślnie 100 kandydatów (`MAX_LLM_CANDIDATES`) przez obsługę wszystkich pozycji; obecnie bez `--preview` wybierane są pierwsze, a niekoniecznie najpilniejsze.
- [ ] Uzgodnić wysyłanie nazw produktów i dokładnych metryk handlowych do LLM, także przy `--dry-run`.

## Uruchomienie próbki

Ustawić lokalnie adres serwera, `DB_NAME`, zgodne `ERP_ALLOWED_DATABASE`, `ERP_WAREHOUSE` oraz konto SELECT-only (`SQL_USER`, `SQL_PASS`). Klucz LLM jest opcjonalny: gdy jest ustawiony, do zewnętrznego API trafiają nazwy produktów i dokładne metryki. Osobne pola z kodem ERP i dostawcą nie są wysyłane, ale mogą występować w nazwie produktu. Z katalogu projektu:

```sh
python main.py --dry-run --preview --save-order-history
```

Raport jest ograniczony do wskazanego magazynu; można go zawęzić przez `--supplier "dokładna nazwa dostawcy"` albo nadpisać magazyn przez `--warehouse SYMBOL`. Próbka nie służy do ekstrapolowania wartości całego zakupu. Raport pozostaje lokalny; opcja `--save-order-history` zapisuje wyłącznie do lokalnej bazy aplikacji.
