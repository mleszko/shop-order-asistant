SELECT t.tw_Symbol AS [SKU],
       t.tw_Id AS [TowarId],
       t.tw_JednMiary AS [Jednostka],
       t.tw_CzasDostawy AS [Czas dostawy],
       t.tw_Nazwa AS [Nazwa],
       COALESCE(NULLIF(LTRIM(RTRIM(af.adrh_NazwaPelna)), N''),
                NULLIF(LTRIM(RTRIM(af.adrh_Nazwa)), N''),
                NULLIF(LTRIM(RTRIM(kf.kh_Symbol)), N''),
                NULLIF(LTRIM(RTRIM(ak.adr_NazwaPelna)), N''),
                NULLIF(LTRIM(RTRIM(ak.adr_Nazwa)), N''),
                NULLIF(LTRIM(RTRIM(kk.kh_Symbol)), N'')) AS [Dostawca],
       CONVERT(decimal(19,4), ISNULL(r.Stan, 0)) AS [Stan obecny],
       CONVERT(decimal(19,4), ISNULL(r.Ilosc14, 0)) AS [Sprzedaż 14 dni],
       CONVERT(decimal(19,4), ISNULL(r.Ilosc30, 0)) AS [Sprzedaż 30 dni],
       CONVERT(decimal(19,4), ISNULL(r.Ilosc365, 0)) AS [Sprzedaż 365 dni],
       CONVERT(decimal(19,4), r.NettoFZ / NULLIF(r.IloscFZ, 0)) AS [Ostatnia cena zakupu netto],
       CONVERT(decimal(19,4), CASE WHEN r.Ilosc14 > 0
                                  THEN r.Netto14 / NULLIF(r.Ilosc14, 0) END)
           AS [Średnia cena sprzedaży netto 14 dni]
FROM
(
    SELECT u.TowarId, MAX(u.Stan) AS Stan, MAX(u.Ilosc14) AS Ilosc14,
           MAX(u.Ilosc30) AS Ilosc30, MAX(u.Ilosc365) AS Ilosc365, MAX(u.Netto14) AS Netto14,
           MAX(u.DokFZ) AS DokFZ, MAX(u.NettoFZ) AS NettoFZ, MAX(u.IloscFZ) AS IloscFZ
    FROM
    (
        SELECT st.TowarId, st.Stan,
               NULL AS Ilosc14, NULL AS Ilosc30, NULL AS Ilosc365, NULL AS Netto14,
               NULL AS DokFZ, NULL AS NettoFZ, NULL AS IloscFZ
        FROM
        (
            SELECT s.st_TowId AS TowarId, SUM(CONVERT(decimal(19,4), s.st_Stan)) AS Stan
            FROM dbo.tw_Stan AS s
            WHERE s.st_MagId = (SELECT m.mag_Id FROM dbo.sl_Magazyn AS m WHERE m.mag_Symbol = ?)
              AND s.st_Stan <> 0
            GROUP BY s.st_TowId
            HAVING SUM(CONVERT(decimal(19,4), s.st_Stan)) <> 0
        ) AS st

        UNION ALL

        SELECT sp.TowarId, NULL,
               sp.Ilosc14, sp.Ilosc30, sp.Ilosc365, sp.Netto14, NULL, NULL, NULL
        FROM
        (
            SELECT s.ob_TowId AS TowarId,
                   SUM(CASE WHEN s.Dni BETWEEN 0 AND 13 THEN s.Ilosc ELSE 0 END) AS Ilosc14,
                   SUM(CASE WHEN s.Dni BETWEEN 0 AND 29 THEN s.Ilosc ELSE 0 END) AS Ilosc30,
                   SUM(s.Ilosc) AS Ilosc365,
                   SUM(CASE WHEN s.Dni BETWEEN 0 AND 13 THEN s.Netto ELSE 0 END) AS Netto14
            FROM
            (
                SELECT w.ob_TowId, w.Ilosc, w.Netto,
                       DATEDIFF(day, w.Dzien, ISNULL(MAX(w.DzienDodatni) OVER (), CONVERT(date, GETDATE()))) AS Dni
                FROM
                (
                    SELECT v.ob_TowId, CONVERT(date, v.dok_DataWyst) AS Dzien,
                           CONVERT(decimal(19,4), ISNULL(v.ob_IloscMag, 0) * ISNULL(v.ob_Znak, 1)) AS Ilosc,
                           CONVERT(decimal(19,4), ISNULL(v.ob_WartNetto, 0) * ISNULL(v.ob_Znak, 1)) AS Netto,
                           CASE WHEN v.dok_Typ IN (2, 4, 21, 62) AND v.ob_IloscMag * ISNULL(v.ob_Znak, 1) > 0
                                THEN CONVERT(date, v.dok_DataWyst) END AS DzienDodatni
                    FROM dbo.vwZstSprzWgKhnt AS v
                    INNER JOIN dbo.tw__Towar AS tx ON tx.tw_Id = v.ob_TowId AND tx.tw_Rodzaj = 1
                    WHERE v.dok_MagId = (SELECT m.mag_Id FROM dbo.sl_Magazyn AS m WHERE m.mag_Symbol = ?)
                      AND v.dok_DataWyst >= DATEADD(day, -364, CONVERT(date, GETDATE()))
                      AND v.dok_DataWyst < DATEADD(day, 1, CONVERT(date, GETDATE()))
                      AND v.dok_Status <> 2
                      AND v.dok_Typ IN (2, 4, 6, 14, 21, 62, 67, 68, 69)
                      AND (v.dok_Typ * 65536 + ISNULL(v.dok_Podtyp, 0)) IN
                          (131072, 131074, 131075, 131076, 131077,
                           262144, 393216, 393217, 393218,
                           1376256, 1376257, 1376258, 1376259, 917504, 917505,
                           4063232, 4390912, 4390913, 4456448, 4521984)
                ) AS w
            ) AS s
            GROUP BY s.ob_TowId
        ) AS sp

        UNION ALL

        SELECT z.TowarId, NULL, NULL, NULL, NULL, NULL,
               z.DokFZ, z.NettoFZ, z.IloscFZ
        FROM
        (
            SELECT f.ob_TowId AS TowarId, f.dok_Id AS DokFZ, f.Netto AS NettoFZ, f.Ilosc AS IloscFZ
            FROM
            (
                SELECT p.ob_TowId, d.dok_Id,
                       SUM(CONVERT(decimal(19,4), p.ob_WartNetto)) AS Netto,
                       SUM(CONVERT(decimal(19,4), p.ob_IloscMag)) AS Ilosc,
                       ROW_NUMBER() OVER
                           (PARTITION BY p.ob_TowId ORDER BY d.dok_DataWyst DESC, d.dok_Id DESC) AS Nr
                FROM dbo.dok__Dokument AS d
                INNER JOIN dbo.dok_Pozycja AS p ON p.ob_DokHanId = d.dok_Id
                WHERE d.dok_Typ = 1
                  AND d.dok_MagId = (SELECT m.mag_Id FROM dbo.sl_Magazyn AS m WHERE m.mag_Symbol = ?)
                  AND d.dok_Status <> 2
                  AND d.dok_DataWyst >= DATEADD(day, 1, DATEADD(year, -1, CONVERT(date, GETDATE())))
                  AND d.dok_DataWyst < DATEADD(day, 1, CONVERT(date, GETDATE()))
                  AND p.ob_IloscMag > 0
                  AND p.ob_WartNetto IS NOT NULL
                GROUP BY p.ob_TowId, d.dok_Id, d.dok_DataWyst
            ) AS f
            WHERE f.Nr = 1
        ) AS z
    ) AS u
    GROUP BY u.TowarId
) AS r
INNER JOIN dbo.tw__Towar AS t ON t.tw_Id = r.TowarId AND t.tw_Rodzaj = 1
LEFT JOIN dbo.dok__Dokument AS d ON d.dok_Id = r.DokFZ
LEFT JOIN dbo.adr_Historia AS af
       ON af.adrh_Id = CASE WHEN NULLIF(d.dok_OdbiorcaId, 0) IS NOT NULL
                            THEN NULLIF(d.dok_OdbiorcaAdreshId, 0)
                            ELSE NULLIF(d.dok_PlatnikAdreshId, 0) END
LEFT JOIN dbo.kh__Kontrahent AS kf
       ON kf.kh_Id = COALESCE(NULLIF(d.dok_OdbiorcaId, 0), NULLIF(d.dok_PlatnikId, 0))
LEFT JOIN dbo.kh__Kontrahent AS kk ON kk.kh_Id = NULLIF(t.tw_IdPodstDostawca, 0)
LEFT JOIN dbo.adr__Ewid AS ak ON ak.adr_IdObiektu = kk.kh_Id AND ak.adr_TypAdresu = 1
WHERE ISNULL(t.tw_Zablokowany, 0) = 0 AND ISNULL(t.tw_Usuniety, 0) = 0
ORDER BY t.tw_Symbol, t.tw_Id
OFFSET 0 ROWS
