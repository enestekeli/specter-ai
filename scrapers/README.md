# Specter.ai Scrapers

Bu klasor artik production source koku degil.

- Production scraper'lar `sources/` altindadir.
- `scrapers/` yalnizca legacy, research ve temporary scriptler icin ayrilir.
- Yeni production entrypoint bu klasore eklenmez.

## Canonical Entrypoint'ler

```bash
python sources/detsis/detsis_kaysis_pipeline.py run-all
python sources/kms/mevzuat_downloader.py --workers 2
python sources/aym/aym_norm_downloader.py --workers 3
python sources/aym/aym_siyasi_parti_downloader.py --workers 3
python sources/aihm/aihm_downloader.py --limit 1 --workers 1
python sources/mevzuatgov/mevzuatgov.py --dry-run
```

## Orchestrator

```bash
python run_source.py --source aihm --limit 1 --workers 1
python run_source.py --source detsis --workers 1
python run_all.py --sources aihm detsis --limit 1 --workers 1
```

## KMS Veri On Kosulu

- Canonical girdi: `config/kurumlar_mevzuatli.json`
- Dosya eksikse KMS source, varsa `config/detsis_master_kurumlar.json` ve `config/detsis_mevzuat_durumu.json` uzerinden fallback liste uretir.
- Bu fallback liste yeniden `config/kurumlar_mevzuatli.json` olarak yazilir.
- Fallback girdileri de yoksa source acik hata mesaji ile durur.

## Monitoring Notlari

- Ilk calistirmada coverage drop alert beklenmez; once baseline state yazilir.
- Varsayilan esikler:
  - `error_rate_threshold=0.05`
  - `coverage_drop_threshold=0.05`
- Alert kanallari: `stdout`, `file`, `webhook`

## Not

Tarihsel arguman listeleri ve ayrintili source notlari zamanla `sources/*` modullerine ve
`docs/architecture/platform.md` belgesine tasinmistir. Bu dosya artik politika ve kisa komut
ozeti olarak tutulur.
