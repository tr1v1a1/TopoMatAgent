"""Generate and settle crystals with the registered 62-element policy."""

import argparse
import os
import shutil
import sys
from tempfile import NamedTemporaryFile
import time
from pathlib import Path

from arch_v2 import ballots
from arch_v2 import physics_worker as physics
from arch_v2.assets import RUNTIME, digest, read, resource_root
from arch_v2.assets import save as write
from arch_v2.generation_loop import run_delivery
from arch_v2.stage_a.common import DATA

from .batch_gates import BatchGates


def settings():
    key = os.environ["API_KEY"].strip()
    base = os.environ["API_BASE_URL"].strip().rstrip("/")
    model = os.environ["MODEL"].strip()
    if not all((key, base, model)):
        raise ValueError("Set API_KEY, API_BASE_URL and MODEL for a live run")
    return key, dict(
        api_base_url=base,
        default_model=model,
        api_provider_mode="external_llm_api",
        default_reasoning_effort="medium",
        request_timeout_seconds=360,
    )


def offline_ballot(body, ids, rank, folder, *args):
    fmt = body["text"]["format"]
    if not (
        fmt["type"] == "json_schema"
        and fmt["strict"]
        and "uniqueItems" not in fmt["schema"]["properties"]["action_ids"]
        and body["reasoning"]["effort"] == "medium"
    ):
        raise ValueError("Offline ballot diverges from external service schema")
    row = dict(
        ids=list(ids)[:1],
        calls=0,
        tokens=0,
        token_upper=0,
        unknown_usage=0,
        retries=0,
        fatal=False,
        status="offline_simulated",
    )
    write(folder / "choice.json", row)
    return row


def offline_settings():
    return "offline", dict(
        api_base_url="https://offline.invalid",
        api_provider_mode="external_llm_api",
        default_model="offline",
        default_reasoning_effort="medium",
    )


def execute(run, smoke, resume, seeds=None, reference=None, target_exports=None):
    result = run_delivery(
        run,
        seeds or DATA / "rep7_seeds.csv",
        reference or resource_root() / "band_gap_processed_5000.csv",
        DATA,
        smoke,
        resume,
        BatchGates(),
        offline_settings if smoke else settings,
        offline_ballot if smoke else ballots.send_ballot,
        external_seeds=seeds is not None,
        target_exports=target_exports,
    )
    if not result.get("release_eligible"):
        raise ValueError(
            f"Delivery incomplete: {result['total_structures']}/{result['target_exports']} "
            f"valid structures ({result['stop_reason']}). Run summary: {run / 'result.json'}"
        )
    return result


def export_input(source, dest):
    if source == dest:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=dest.parent, delete=False) as temp:
        staged = Path(temp.name)
    try:
        shutil.copyfile(source, staged)
        try:
            os.link(staged, dest)
        except FileExistsError:
            if not dest.is_file() or digest(source) != digest(dest):
                raise FileExistsError(
                    f"Output already exists with different contents: {dest}"
                )
    finally:
        staged.unlink()


def main():
    if sys.argv[1:2] == ["worker"]:
        del sys.argv[1]
        physics.main()
        return
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--run", action="store_true")
    modes.add_argument("--smoke-test", action="store_true")
    modes.add_argument("--resume", type=Path)
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument(
        "--seeds", type=Path, default=os.environ.get("SEED_PATH") or None
    )
    parser.add_argument(
        "--reference", type=Path, default=os.environ.get("DATASET_PATH") or None
    )
    parser.add_argument(
        "--target-exports", type=int, default=os.environ.get("TARGET_EXPORTS") or None
    )
    parser.add_argument(
        "--output", type=Path, default=os.environ.get("OUTPUT_JSON") or None
    )
    args = parser.parse_args()
    output = args.output.resolve() if args.output else None
    if output == (RUNTIME.parent / "input.json").resolve():
        parser.error("Choose an output distinct from the archived input.json")
    if args.target_exports is not None and args.target_exports < 1:
        parser.error("--target-exports must be positive")
    root = Path(os.environ.get("OUTPUT_DIR") or RUNTIME.parent / "runs")
    run = (
        args.resume or args.run_dir or root / time.strftime("stage_a_%Y%m%d_%H%M%S")
    ).resolve()
    run.parent.mkdir(parents=True, exist_ok=True)
    smoke = args.smoke_test
    if args.resume:
        contract = read(run / "contract.json")
        smoke = contract.get("smoke", contract["limits"]["target_exports"] == 2)
        for path, key in ((args.seeds, "seed_csv"), (args.reference, "reference")):
            if path is not None and path.resolve() != Path(contract[key]).resolve():
                parser.error(f"Resume input differs from the run contract: {key}")
        if (
            args.target_exports is not None
            and args.target_exports != contract["limits"]["target_exports"]
        ):
            parser.error("Resume target differs from the run contract")
    result = execute(
        run, smoke, bool(args.resume), args.seeds, args.reference, args.target_exports
    )
    from .settlement import settle

    if not settle(run)["release_eligible"]:
        raise ValueError("Physical settlement incomplete")
    source = run / "input.json"
    if output:
        export_input(source, output)
    print(
        f"Generated {result['total_structures']} valid structures: {source}", flush=True
    )
    if output and output != source:
        print(f"Additional JSON copy: {output}")
    print(
        f"V5 S.U.N. {result['Y_S']}, project strict {result['Y_T']}, "
        f"high-confidence {result['Y_T_invest']}. Run summary: {run / 'result.json'}"
    )


if __name__ == "__main__":
    main()
