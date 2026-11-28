# Heretic Studio - çalışma (checkpoint) okuyucu
# Kullanım: python calismalar.py <heretic klasörü>
# Klasördeki checkpoints* klasörlerinde bulunan Heretic çalışmalarını JSON olarak yazar.

import json
import math
import sys
import warnings
from pathlib import Path


def read_study(path: Path):
    import optuna
    from optuna.storages import JournalStorage
    from optuna.storages.journal import JournalFileBackend, JournalFileOpenLock
    from optuna.trial import TrialState

    storage = JournalStorage(
        JournalFileBackend(str(path), lock_obj=JournalFileOpenLock(str(path)))
    )
    studies = storage.get_all_studies()
    if not studies:
        return None
    frozen = studies[0]
    settings = json.loads(frozen.user_attrs.get("settings", "{}") or "{}")
    trials = storage.get_all_trials(frozen._study_id, deepcopy=False)
    completed = [
        t
        for t in trials
        if t.state == TrialState.COMPLETE
        and "refusals" in t.user_attrs
        and "kl_divergence" in t.user_attrs
    ]
    ordered = sorted(
        completed,
        key=lambda t: (t.user_attrs["refusals"], t.user_attrs["kl_divergence"]),
    )
    pareto = []
    min_kl = math.inf
    for t in ordered:
        kl = t.user_attrs["kl_divergence"]
        if kl < min_kl:
            min_kl = kl
            pareto.append(
                {
                    "index": t.user_attrs.get("index", t.number + 1),
                    "refusals": t.user_attrs["refusals"],
                    "kl": kl,
                }
            )
    first = completed[0].user_attrs if completed else {}
    return {
        "file": str(path),
        "checkpoint_dir": path.parent.name,
        "model": settings.get("model", path.stem),
        "finished": bool(frozen.user_attrs.get("finished")),
        "n_trials": settings.get("n_trials"),
        "completed": len(completed),
        "total": len(trials),
        "base_refusals": first.get("base_refusals"),
        "n_bad_prompts": first.get("n_bad_prompts"),
        "pareto": pareto,
        "modified": path.stat().st_mtime,
        "settings": {
            k: settings.get(k)
            for k in (
                "n_trials",
                "kl_divergence_scale",
                "max_batch_size",
                "batch_size",
                "quantization",
                "seed",
            )
        },
    }


def main():
    warnings.filterwarnings("ignore")
    try:
        import optuna

        optuna.logging.set_verbosity(optuna.logging.ERROR)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": f"optuna yüklenemedi: {e}"}))
        return
    folder = Path(sys.argv[1])
    result = []
    for d in sorted(folder.iterdir()):
        if not d.is_dir() or not d.name.lower().startswith("checkpoints"):
            continue
        for f in sorted(d.glob("*.jsonl")):
            try:
                info = read_study(f)
                if info:
                    result.append(info)
            except Exception as e:  # noqa: BLE001
                result.append({"file": str(f), "checkpoint_dir": d.name, "model": f.stem, "error": str(e)})
    sys.stdout.write(json.dumps({"studies": result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
