import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pymatgen.core import Lattice, Structure

from arch_v2 import campaign_state
from arch_v2.assets import read
from arch_v2.generation_loop import run_delivery
from arch_v2.stage_a.common import DATA
from arch_v2.stage_a.intake import load_external_seeds, reference_scope
from arch_v2.stage_a.runner import export_input


class ExternalInputs(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.raw = Structure(
            Lattice.cubic(4), ["Na", "Cl"], [[0, 0, 0], [0.5, 0.5, 0.5]]
        ).as_dict()

    def write_json(self, name, value):
        path = self.folder / name
        path.write_text(json.dumps(value))
        return path

    def test_csv_ids_and_energies(self):
        path = self.folder / "panel.csv"
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(
                stream, ["mbid", "id", "structure", "e_hull_distance"]
            )
            writer.writeheader()
            for meta in ({}, {"mbid": "A", "e_hull_distance": "-0.1"}, {"id": "A"}):
                writer.writerow(dict(meta, structure=json.dumps(self.raw)))
        rows = load_external_seeds(path)
        self.assertEqual([r["id"] for r in rows], ["seed_0000", "A", "A_2"])
        self.assertEqual([r["e_hull_distance"] for r in rows], [0, -0.1, 0])
        self.assertTrue(
            all(r["orbits"] > 0 and r["prototype"] and r["sg"] > 0 for r in rows)
        )
        self.assertEqual(rows[0]["chemsys"], "Cl-Na")
        self.assertEqual(
            campaign_state.initial_state(self.folder, rows)["nodes"][0]["energy"], 0
        )

    def test_json_shapes_and_filters(self):
        layer = Structure(
            Lattice.cubic(4, pbc=(True, True, False)), ["Cl"], [[0, 0, 0]]
        )
        invalid = [
            {},
            dict(self.raw, sites=[]),
            layer.as_dict(),
            Structure(Lattice.cubic(4), ["He"], [[0, 0, 0]]).as_dict(),
            Structure(Lattice.cubic(4), ["Cu"], [[0, 0, 0]]).as_dict(),
        ]
        panel = [*invalid, self.raw, {"id": "chosen", "structure": self.raw}]
        for value in (panel, {"seeds": panel}):
            rows = load_external_seeds(self.write_json("panel.json", value))
            self.assertEqual([r["id"] for r in rows], ["seed_0000", "chosen"])
        with self.assertRaisesRegex(ValueError, "No usable external seeds"):
            load_external_seeds(self.write_json("empty.json", invalid))

    def test_reference_counts_rows_and_reduced_formulas(self):
        path = self.write_json("reference.json", [self.raw, self.raw])
        self.assertEqual(reference_scope(path), ({"NaCl"}, 2))
        with self.assertRaisesRegex(ValueError, "Empty reference dataset"):
            reference_scope(self.write_json("empty-reference.json", []))

    def test_live_contract_and_resume(self):
        bank = read(campaign_state.packed_bank())["records"]
        seed_id = bank[0]["id"]
        seeds = self.write_json("seeds.json", [{"id": seed_id, "structure": self.raw}])
        reference = self.write_json("reference.json", [self.raw])
        run = self.folder / "run"
        service = dict(
            api_base_url="https://example.invalid/v1",
            api_provider_mode="external_llm_api",
            default_model="custom",
            default_reasoning_effort="medium",
        )

        def delivery(resume=False):
            return run_delivery(
                run,
                seeds,
                reference,
                DATA,
                False,
                resume,
                None,
                lambda: ("test", dict(service)),
                None,
                external_seeds=True,
                target_exports=3,
            )

        with patch("arch_v2.generation_loop.PersistentPhysicsPool"), patch(
            "arch_v2.stage_a.batch_control.run_batch", return_value=False
        ) as batch, patch(
            "arch_v2.terminal.verify_terminal",
            return_value={"settled": True, "settlement_seconds": 0, "wall_seconds": 1},
        ):
            delivery()
            contract = read(run / "contract.json")
            self.assertEqual(contract["limits"]["target_exports"], 3)
            self.assertFalse(contract["smoke"])
            self.assertNotIn(seed_id, {r["id"] for r in batch.call_args.args[3]})
            self.assertEqual(batch.call_args.args[5], {"NaCl"})
            self.assertTrue(delivery(resume=True)["settled"])
            service["default_model"] = "changed"
            with self.assertRaisesRegex(ValueError, "service identity"):
                delivery(resume=True)
            reference.write_text("[]")
            with self.assertRaisesRegex(ValueError, "resources differ"):
                delivery(resume=True)

    def test_output_copy_is_repeatable_and_preserves_existing_content(self):
        source = self.write_json("structures.json", [self.raw])
        dest = self.folder / "output" / "copy.json"
        export_input(source, dest)
        export_input(source, dest)
        self.assertEqual(dest.read_bytes(), source.read_bytes())
        dest.write_text("already here")
        with self.assertRaises(FileExistsError):
            export_input(source, dest)
        self.assertEqual(dest.read_text(), "already here")
