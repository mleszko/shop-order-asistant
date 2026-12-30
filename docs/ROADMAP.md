# Plan Wdrożenia (Etapy)

- [x] **Etap 1: Szkielet i Mock ERP** – struktura katalogów, `config.py`, generator syntetycznych danych (`--mock`: promocje gazetkowe, kartony po 6 szt., niedomknięte MOQ dostawcy) + bazowe testy `pytest`.
- [x] **Etap 2: Silnik reguł i SQLite Anti-Spam** – logika deterministyczna (rotacja, zaokrąglanie do `pack_size`, kalkulacja MOQ), lockfile oraz historia rekomendacji w `state.db` + testy.
- [x] **Etap 3: Graf agentów (LangGraph)** – `analyst_agent_node` (analiza marży, Wielkanocy, pogody) + `verifier_loop_node` (pętla sanity-check) ze Structured Outputs.
- [x] **Etap 4: Outputy (HTML + SMTP + XLSX)** – generator samodzielnego, edytowalnego pliku HTML do podlinkowania w ERP oraz wysyłka maila (`--dry-run` zapisuje lokalnie).
- [x] **Etap 5: Wdrożenie pod VPN** – podmiana `query.sql` pod produkcyjny widok MS SQL Server u klienta i konfiguracja Harmonogramu Zadań Windows.