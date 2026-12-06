"""Migração do histórico: os ativos que são classes de ações passam de asset a class."""

import json
from decimal import Decimal

from .errors import ValidationError
from .fmt import csv_bytes, json_bytes, read_csv
from .ohlc import OHLC_HEADER, PRICES_HEADER
from .store import DIVIDENDS, INSTRUMENTS, MANIFEST, OHLC, OHLC_ADJUSTED, SUMS, Transaction, sha256_hex, sums_text


def _csv_file(rel, data, header, classes):
    """Novo conteúdo do CSV, ou None se nada mudar."""
    head, rows = read_csv(data)
    if head != header:
        raise ValidationError(f"{rel}: cabeçalho inesperado")
    todo = [row for row in rows if row[2] == "asset" and row[1] in classes]
    if not todo:
        return None
    if csv_bytes(head, rows) != data:
        raise ValidationError(f"{rel}: o CSV não se reproduz byte a byte, não é seguro reescrevê-lo")
    for row in todo:
        row[2] = "class"
    return csv_bytes(head, rows)


def _retag(items, classes):
    changed = False
    for item in items:
        if isinstance(item, dict) and item.get("asset_type") == "asset" and item.get("code") in classes:
            item["asset_type"] = "class"
            changed = True
    return changed


def _json_file(rel, data, pick, classes):
    """Novo conteúdo do JSON, ou None se nada mudar. `pick` devolve as entradas com asset_type."""
    doc = json.loads(data.decode("utf-8"), parse_float=Decimal)
    if json_bytes(doc) != data:
        raise ValidationError(f"{rel}: o JSON não se reproduz byte a byte, não é seguro reescrevê-lo")
    if not _retag(pick(doc), classes):
        return None
    return json_bytes(doc)


def _movers(doc):
    return [doc.get("biggest_riser"), doc.get("biggest_faller")]


def run_retype(repo, classes, log=print):
    """Reescreve todo o histórico com os códigos em `classes` como class. Devolve os ficheiros alterados.

    É idempotente: sem ativos por converter não escreve nada.
    """
    if not classes:
        log("Nenhuma classe de ações registada: nada a converter.")
        return []
    tx = Transaction(repo)
    manifest = repo.load_manifest()
    for day in sorted(repo.price_days()):
        rel = repo.prices_rel(day)
        new = _csv_file(rel, repo.read(rel), PRICES_HEADER, classes)
        if new is not None:
            tx.put(rel, new)
            manifest["days"][day.isoformat()]["sha256"] = sha256_hex(new)
    for rel in (OHLC, OHLC_ADJUSTED):
        data = repo.read(rel)
        new = None if data is None else _csv_file(rel, data, OHLC_HEADER, classes)
        if new is not None:
            tx.put(rel, new)
    jobs = [(DIVIDENDS, lambda d: d.get("policies", [])), (INSTRUMENTS, lambda d: d.get("instruments", []))]
    jobs += [(repo.snapshot_rel(d), lambda d: d.get("instruments", [])) for d in repo.snapshot_days()]
    jobs += [(repo.payouts_rel(d), lambda d: d.get("payouts", [])) for d in sorted(repo.payout_days())]
    jobs += [(repo.summary_rel(d), _movers) for d in sorted(repo.price_days())]
    for rel, pick in jobs:
        data = repo.read(rel)
        new = None if data is None else _json_file(rel, data, pick, classes)
        if new is not None:
            tx.put(rel, new)
    if not tx.staged:
        log("Histórico já está com os três tipos: nada a converter.")
        return []
    if any(rel.startswith("prices/") for rel in tx.staged):
        if json_bytes(repo.read_json(MANIFEST)) != repo.read(MANIFEST):
            raise ValidationError(f"{MANIFEST}: o JSON não se reproduz byte a byte, não é seguro reescrevê-lo")
        tx.put(MANIFEST, json_bytes(manifest))
    tx.put(SUMS, sums_text(tx))
    changed = tx.commit()
    log(f"Histórico convertido: {len(changed)} ficheiros alterados.")
    return changed
