SELECT N'ZD' AS kind, d.dok_Id, p.ob_Id, d.dok_MagId, p.ob_TowId,
       NULLIF(d.dok_PlatnikId, 0) AS supplier_id,
       CONVERT(date, d.dok_DataWyst) AS issued_on, CONVERT(decimal(19,4), p.ob_IloscMag) AS qty
FROM dbo.dok__Dokument AS d
JOIN dbo.dok_Pozycja AS p ON p.ob_DokHanId = d.dok_Id
JOIN dbo.sl_Magazyn AS m ON m.mag_Id = d.dok_MagId AND m.mag_Symbol = ?
LEFT JOIN dbo.adr_Historia AS a ON a.adrh_Id = NULLIF(d.dok_PlatnikAdreshId, 0)
LEFT JOIN dbo.kh__Kontrahent AS k ON k.kh_Id = NULLIF(d.dok_PlatnikId, 0)
WHERE d.dok_Typ = 15 AND ISNULL(d.dok_Status, 0) <> 2
  AND UPPER(LTRIM(d.dok_NrPelny)) + N' ' LIKE N'ZD[ /-]%'
  AND UPPER(LTRIM(ISNULL(a.adrh_NazwaPelna, N''))) <> N'PRZECENA'
  AND UPPER(LTRIM(ISNULL(a.adrh_Nazwa, N''))) <> N'PRZECENA'
  AND UPPER(LTRIM(ISNULL(k.kh_Symbol, N''))) <> N'PRZECENA'
  AND d.dok_DataWyst >= DATEADD(day, -89, CONVERT(date, GETDATE()))
  AND d.dok_DataWyst < DATEADD(day, 1, CONVERT(date, GETDATE()))
  AND p.ob_TowId IS NOT NULL AND p.ob_IloscMag > 0
UNION ALL
SELECT N'PZ', d.dok_Id, p.ob_Id, d.dok_MagId, p.ob_TowId,
       NULLIF(d.dok_PlatnikId, 0), CONVERT(date, d.dok_DataWyst), CONVERT(decimal(19,4), p.ob_IloscMag)
FROM dbo.dok__Dokument AS d
JOIN dbo.dok_Pozycja AS p ON p.ob_DokMagId = d.dok_Id
JOIN dbo.sl_Magazyn AS m ON m.mag_Id = d.dok_MagId AND m.mag_Symbol = ?
WHERE d.dok_Typ = 10 AND d.dok_Status = 1
  AND d.dok_DataWyst >= DATEADD(day, -89, CONVERT(date, GETDATE()))
  AND d.dok_DataWyst < DATEADD(day, 1, CONVERT(date, GETDATE()))
  AND p.ob_TowId IS NOT NULL AND p.ob_IloscMag > 0
