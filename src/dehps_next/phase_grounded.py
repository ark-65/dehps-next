import argparse
import fcntl
from pathlib import Path
from .config import Settings
from .db import Database
from .phase_shadow import Guard, Ledger
from .phase_feedback_origins import prepare


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = Ledger(args.out)
    db = Database(Settings.from_env())
    try:
        with (root.path / (args.mode + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.mode == "transfer-prepare":
                prepare(db, root, Guard(db), size=360, offset=720, transfer=True)
            elif args.mode == "transfer-read-settled":
                from .phase_settlement_audit import inspect_panel

                guard = Guard(db)
                guard()
                inspect_panel(db, root, guard)
            elif args.mode == "transfer-forward":
                from . import phase_receipt
                from .phase_calibration_forward import tick

                guard = Guard(db)
                guard()
                tick(db, root, guard, interface=phase_receipt, trial="transfer", stream="typed-forward")
            elif args.mode in ("transfer-freeze", "transfer-compare", "transfer-diagnose"):
                from .phase_receipt_trial import compare, diagnose, freeze

                if args.mode == "transfer-freeze":
                    freeze(db, root)
                else:
                    guard = Guard(db)
                    guard()
                    (compare if args.mode == "transfer-compare" else diagnose)(db, root, guard)
            elif args.mode in ("read-forward", "read-replay"):
                from .phase_settlement_audit import inspect

                guard = Guard(db)
                guard()
                inspect(db, root, guard, historical=args.mode == "read-replay")
            elif args.mode == "prepare":
                prepare(db, root, Guard(db))
            elif args.mode == "calibrated-forward":
                from .phase_calibration_forward import tick

                guard = Guard(db)
                guard()
                tick(db, root, guard)
            elif args.mode == "calibrate":
                from .phase_calibration import validate

                guard = Guard(db)
                guard()
                validate(db, root, guard)
            elif args.mode == "freeze":
                from .phase_feedback_trial import freeze

                freeze(db, root)
            elif args.mode == "diagnose":
                from .phase_feedback_diagnosis import diagnose

                diagnose(db, root, Guard(db))
            elif args.mode in ("compare", "forward"):
                from .phase_feedback_trial import compare, forward_tick

                guard = Guard(db)
                guard()
                (compare if args.mode == "compare" else forward_tick)(db, root, guard)
            else:
                raise ValueError(args.mode)
    finally:
        db.close()


if __name__ == "__main__":
    main()
