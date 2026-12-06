"""Três tipos de instrumento: company, class (classe de ações) e asset."""

import json
import unittest
from datetime import date

from cnadump import events as ev
from cnadump.errors import ValidationError
from cnadump.fmt import json_bytes, read_csv
from cnadump.retype import run_retype
from cnadump.store import Repo
from cnadump.verify import verify_repo
from tests.builders import D25, D26, D27, NOW, StandardWorldCase

HEADER = "date,code,asset_type,event,factor,shares_before,shares_after,document_id,notes\n"


class ThreeTypesCase(StandardWorldCase):
    def setUp(self):
        super().setUp()
        self.add_class(False)

    def add_class(self, flag):
        """NTENV é uma classe de NEWTE; na base de dados continua a ser uma linha de assets."""
        self.world.assets = [a for a in self.world.assets if a["code"] != "NTENV"]
        self.world.add_asset("NTENV", "Classe NEWTE", 4.5, owner="NEWTE", is_share_class=flag)
        self.world.held[("NTENV", "asset")] = 1000
        for day in (D25, D26, D27):
            self.world.price_history = [
                r for r in self.world.price_history if not (r["code"] == "NTENV" and r["timestamp"].date() == day)
            ]
        for day in (D25, D26, D27):
            for minute in (11 * 60, 15 * 60, 22 * 60):
                self.world.tick(day, minute // 60, minute % 60, "NTENV", "asset", 4.5)
        self.world.sync_prices()

    def types(self, rel):
        _, rows = read_csv(self.repo.read(rel))
        return {(r[1], r[2]) for r in rows}


class GenerationTests(ThreeTypesCase):
    def setUp(self):
        super().setUp()
        self.add_class(True)

    def test_a_classe_e_gravada_como_class_em_todos_os_ficheiros(self):
        self.generator(NOW).run_day()
        for rel in ("prices/2026/2026-10-27.csv", "daily/ohlc.csv"):
            found = self.types(rel)
            self.assertIn(("NTENV", "class"), found)
            self.assertNotIn(("NTENV", "asset"), found)
            self.assertIn(("ACSCP", "asset"), found)
            self.assertIn(("NEWTE", "company"), found)
        snapshot = {(i["code"], i["asset_type"]) for i in self.repo.read_json("snapshots/2026-10-27.json")["instruments"]}
        self.assertEqual({k for k in snapshot if k[0] in ("NTENV", "ACSCP", "NEWTE")},
                         {("NTENV", "class"), ("ACSCP", "asset"), ("NEWTE", "company")})
        held = {i["code"]: i["shares_in_circulation"] for i in self.repo.read_json("snapshots/2026-10-27.json")["instruments"]}
        self.assertEqual(held["NTENV"], 1000)
        registry = {(i["code"], i["asset_type"]) for i in self.repo.read_json("instruments.json")["instruments"]}
        self.assertIn(("NTENV", "class"), registry)
        self.assertEqual(verify_repo(self.repo).errors, [])

    def test_politicas_de_dividendos_usam_o_tipo_do_arquivo(self):
        self.world.add_dividend("NTENV", "asset", 10, 3, "2026-10-20T22:00:00Z", "2026-10-27T22:00:00Z")
        self.world.add_dividend("ACSCP", "asset", 10, 3, "2026-10-20T22:00:00Z", "2026-10-27T22:00:00Z")
        self.generator(NOW).run_day()
        kinds = {p["code"]: p["asset_type"] for p in self.repo.read_json("dividends.json")["policies"]}
        self.assertEqual((kinds["NTENV"], kinds["ACSCP"]), ("class", "asset"))

    def test_sem_classes_nada_muda(self):
        self.add_class(False)
        self.generator(NOW).run_day()
        self.assertIn(("NTENV", "asset"), self.types("daily/ohlc.csv"))

    def test_um_evento_com_o_tipo_antigo_gera_aviso(self):
        self.generator(NOW).run_day()
        (self.root / "events.csv").write_text(
            HEADER + "2026-10-26,NTENV,asset,split,2,100,200,,\n2026-10-26,NTENV,class,issuance,,200,300,,\n",
            encoding="utf-8",
        )
        report = verify_repo(self.repo)
        self.assertEqual(report.errors, [])
        self.assertEqual(len([w for w in report.warnings if "tipo errado" in w]), 1)
        self.assertIn("NTENV (asset)", [w for w in report.warnings if "tipo errado" in w][0])


class RetypeTests(ThreeTypesCase):
    def migrate(self):
        self.add_class(True)
        source = self.generator(NOW).source
        return run_retype(self.repo, source.class_codes(), self.logs.append)

    def archive_legacy(self):
        self.generator(NOW).run_day()
        self.assertIn(("NTENV", "asset"), self.types("daily/ohlc.csv"))

    def test_converte_todo_o_historico_e_o_arquivo_fica_integro(self):
        self.archive_legacy()
        payout = {"schema_version": 1, "date": "2026-11-01", "payouts": [
            {"code": "NTENV", "asset_type": "asset", "total_paid": 1}, {"code": "ACSCP", "asset_type": "asset"}]}
        (self.root / "dividend_payouts").mkdir()
        (self.root / "dividend_payouts/2026-11-01.json").write_bytes(json_bytes(payout))
        summary = self.repo.read_json("summary/2026-10-26.json")
        summary["biggest_riser"] = {"code": "NTENV", "asset_type": "asset"}
        summary["biggest_faller"] = {"code": "ACSCP", "asset_type": "asset"}
        (self.root / "summary/2026-10-26.json").write_bytes(json_bytes(summary))
        changed = self.migrate()
        moved = self.repo.read_json("summary/2026-10-26.json")
        self.assertEqual((moved["biggest_riser"]["asset_type"], moved["biggest_faller"]["asset_type"]), ("class", "asset"))
        for rel in ("prices/2026/2026-10-25.csv", "prices/2026/2026-10-27.csv", "daily/ohlc.csv", "daily/ohlc_adjusted.csv",
                    "snapshots/2026-10-27.json", "instruments.json", "dividend_payouts/2026-11-01.json", "SHA256SUMS",
                    "manifest.json"):
            self.assertIn(rel, changed)
        for rel in ("daily/ohlc.csv", "daily/ohlc_adjusted.csv", "prices/2026/2026-10-26.csv"):
            found = self.types(rel)
            self.assertIn(("NTENV", "class"), found)
            self.assertNotIn(("NTENV", "asset"), found)
            self.assertIn(("ACSCP", "asset"), found)
        kinds = {p["code"]: p["asset_type"] for p in self.repo.read_json("dividend_payouts/2026-11-01.json")["payouts"]}
        self.assertEqual(kinds, {"NTENV": "class", "ACSCP": "asset"})
        self.assertEqual([e for e in verify_repo(self.repo).errors if "dividend_payouts" not in e], [])

    def test_o_historico_convertido_e_igual_ao_gerado_de_raiz(self):
        self.archive_legacy()
        self.migrate()
        migrated = self.tree()
        self.repo = Repo(self.root / "fresco")
        self.generator(NOW).run_day()
        fresh = self.tree()
        compared = [rel for rel in migrated if rel.startswith(("prices/", "daily/"))]
        self.assertTrue(compared)
        for rel in compared:
            self.assertEqual(fresh["fresco/" + rel] if "fresco/" + rel in fresh else None, migrated[rel], rel)

    def test_e_idempotente(self):
        self.archive_legacy()
        self.assertTrue(self.migrate())
        before = self.tree()
        self.assertEqual(run_retype(self.repo, {"NTENV"}, self.logs.append), [])
        self.assertEqual(self.tree(), before)

    def test_sem_classes_nao_escreve_nada(self):
        self.archive_legacy()
        before = self.tree()
        self.assertEqual(run_retype(self.repo, set(), self.logs.append), [])
        self.assertEqual(self.tree(), before)

    def test_o_dia_seguinte_e_arquivado_sem_conflito_de_imutabilidade(self):
        self.archive_legacy()
        self.migrate()
        D28 = date(2026, 10, 28)
        self.world.fill_day(D28)
        self.world.sync_prices()
        from tests.builders import lisbon_now
        self.generator(lisbon_now(D28, 23, 17)).run_day()
        self.assertEqual(self.types("daily/ohlc.csv") & {("NTENV", "asset")}, set())
        self.assertEqual(verify_repo(self.repo).errors, [])

    def test_um_csv_que_nao_se_reproduz_nao_e_reescrito(self):
        self.archive_legacy()
        path = self.root / "prices/2026/2026-10-26.csv"
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        before = self.tree()
        self.add_class(True)
        with self.assertRaises(ValidationError):
            run_retype(self.repo, {"NTENV"}, self.logs.append)
        self.assertEqual(self.tree(), before)


class EventTests(unittest.TestCase):
    def test_o_events_aceita_os_tres_tipos_e_recusa_outros(self):
        rows = "".join(f"2026-10-26,X,{t},ipo,,,100,,\n" for t in ("company", "class", "asset"))
        events, errors = ev.parse_events((HEADER + rows).encode("utf-8"))
        self.assertEqual((len(events), errors), (3, []))
        _, errors = ev.parse_events((HEADER + "2026-10-26,X,classe,ipo,,,100,,\n").encode("utf-8"))
        self.assertIn("company, class ou asset", errors[0])


if __name__ == "__main__":
    unittest.main()
