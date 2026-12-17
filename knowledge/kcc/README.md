# Kisan Call Centre (KCC) Dataset Folder

Place your downloaded **data.gov.in Kisan Call Centre (KCC) CSV** file(s) inside this folder (`knowledge/kcc/`).

- Expected/auto-detected columns (configurable in `api/kcc_loader.py` `DEFAULT_KCC_COLUMN_MAP`):
  - Question: `QueryText` / `Question` / `Query`
  - Expert Answer: `KccAns` / `Answer` / `Advice`
  - Crop: `Crop` / `Commodity`
  - State: `StateName` / `State` (automatically filtered to **Andhra Pradesh** and **Telangana** when present)
  - District: `DistrictName` / `District`

Then run:
```bash
python ingest_knowledge.py
python evaluate_rag.py
```
