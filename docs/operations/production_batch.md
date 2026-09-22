# Production Batch

Bu belge, `danistay`, `yargitay` ve auth/WAF bloklu alt yuzeyler haricindeki mevcut source'larin tek komutta calistirilmasi icin tutulur.

## Public Batch

Toplu production batch script'i:

- `scripts/run_public_production_batch.ps1`

Bu batch varsayilan olarak su source'lari icerir:

- `kms`
- `aihm`
- `aym_norm`
- `aym_siyasi_parti`
- `aym_bireysel_emsal`
- `detsis`
- `rekabet`
- `kvkk`
- `mevzuatgov`
- `kik`
- `spk`
- `tihek`
- `ombudsman`
- `epdk`
- `bddk`
- `hsk`
- `masak`
- `rtuk`
- `uyusmazlik`
- `ysk`
- `sayistay`
- `sigorta_tahkim`
- `tbb_hakem_heyeti`
- `resmi_gazete`
- `tbmm_acik_veri`
- `istac`
- `tff_tahkim`

Not:

- `danistay` varsayilan olarak dahil degildir.
- `yargitay` ve `uyap_emsal` source olarak kayitli degildir; acquisition backlog'da bekler.
- `sayistay` source'u batch'e dahildir, ancak `Genel Kurul` alt hatti canli ortamda WAF bloklu olabilir.
- `tbb_hakem_heyeti` ve `sigorta_tahkim` sadece acik belge corpus'unu kapsar; bireysel karar corpus'u auth-gated oldugu icin batch disi kapsamdadir.

Kenar backlog:

- `docs/operations/acquisition_backlog.md`

## Kullanim

Gercek batch:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_public_production_batch.ps1
```

Limitli smoke:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_public_production_batch.ps1 -Limit 1 -Parallel 2
```

Dry-run smoke:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_public_production_batch.ps1 -DryRun -Limit 1 -Parallel 2
```

Danistay'i manuel olarak eklemek istenirse:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_public_production_batch.ps1 -IncludeDanistay
```

## Notlar

- `-DryRun` secildiginde `aihm`, `aym_norm`, `aym_siyasi_parti` ve `detsis` otomatik disarida birakilir; cunku bu source'lar `--dry-run` desteklemez.
- `-Limit` secildiginde `detsis` otomatik disarida birakilir; cunku bu source `--limit` desteklemez.
- Log ve global ozet `run_all.py` tarafinda yazilir:
  - `data/raw/global_run_summary.json`
  - `logs/run_all/`
