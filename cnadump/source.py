"""Leitura dos dados públicos: só GET e a RPC de agregados."""

from datetime import date

from .client import parse_json
from .errors import ValidationError
from .fmt import to_decimal
from .model import ASSET_TYPES, Close, Instrument
from .timeutil import format_utc, format_utc_seconds, lisbon_date, parse_timestamp

PRICE_COLUMNS = "code,asset_type,price,timestamp,guild_id"
COMPANY_COLUMNS = "code,name,current_price,shares_total,creation_date"
ASSET_COLUMNS = "code,name,current_price,shares_total,is_index,is_share_class,owner_company_code,creation_date"
DIVIDEND_COLUMNS = "code,asset_type,percentage,distribution_days,next_distribution,last_distribution"
TAX_COLUMNS = "juros,income,iva,last_changed"
PAYOUT_COLUMNS = "code,asset_type,paid_at,percentage,pool,total_paid,total_shares,origin,payments,guild_id"
CLOSE_COLUMNS = "day,snapshot_at,origin,instruments"
# A base de dados apaga os fechos depois disto.
CLOSE_RETENTION_DAYS = 15


def db_type(asset_type, code, class_codes):
    """Tipo do arquivo para um tipo da base de dados: um ativo marcado como classe passa a class."""
    return "class" if asset_type == "asset" and code in class_codes else asset_type


def _instrument(row, asset_type):
    try:
        price = to_decimal(row["current_price"])
        if not price.is_finite():
            raise ValueError("preço atual não finito")
        created = row.get("creation_date")
        return Instrument(
            code=str(row["code"]),
            name=str(row["name"]),
            asset_type=asset_type,
            is_index=bool(row.get("is_index", False)),
            owner_company_code=row.get("owner_company_code"),
            price=price,
            shares_total=int(row["shares_total"]),
            created_on=lisbon_date(parse_timestamp(created)) if created else None,
            is_share_class=bool(row.get("is_share_class", False)),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise ValidationError(f"Instrumento ilegível em {asset_type}: {exc}") from exc


def _stamp(value):
    return format_utc(parse_timestamp(value)) if value else None


class Source:
    def __init__(self, client):
        self.client = client
        self._assets = None

    def _asset_rows(self):
        if self._assets is None:
            self._assets = self.client.select("assets", [("select", ASSET_COLUMNS), ("order", "code.asc")])
        return self._assets

    def class_codes(self):
        """Códigos dos ativos que são classes de ações."""
        return {str(r["code"]) for r in self._asset_rows() if r.get("is_share_class")}

    def first_day(self):
        """Primeiro dia civil de Lisboa com ticks, ou None se a tabela estiver vazia."""
        reply = self.client.request(
            "GET", "/rest/v1/price_history", [("select", "timestamp"), ("order", "timestamp.asc"), ("limit", "1")]
        )
        rows = parse_json(reply.body)
        if not rows:
            return None
        return lisbon_date(parse_timestamp(rows[0]["timestamp"]))

    def price_rows(self, start, end):
        """Linhas brutas de [start, end), em ordem determinística e com a contagem conferida."""
        params = [
            ("select", PRICE_COLUMNS),
            ("timestamp", f"gte.{format_utc_seconds(start)}"),
            ("timestamp", f"lt.{format_utc_seconds(end)}"),
            ("order", "timestamp.asc,id.asc"),
        ]
        classes = self.class_codes()
        return [dict(r, asset_type=db_type(r.get("asset_type"), r.get("code"), classes)) for r in self.client.select("price_history", params)]

    def instruments(self):
        companies = self.client.select("companies", [("select", COMPANY_COLUMNS), ("order", "code.asc")])
        assets = [_instrument(r, "class" if r.get("is_share_class") else "asset") for r in self._asset_rows()]
        return [_instrument(r, "company") for r in companies] + assets

    def held_shares(self):
        """Shares detidas por instrumento. Os que não aparecem têm zero."""
        held, classes = {}, self.class_codes()
        for row in self.client.rpc("rpc_get_market_aggregates"):
            try:
                shares = int(row["held_shares"])
                if shares < 0:
                    raise ValueError("shares negativas")
                code = str(row["code"])
                held[(code, db_type(str(row["asset_type"]), code, classes))] = shares
            except (KeyError, ValueError, TypeError) as exc:
                raise ValidationError(f"Agregado de shares ilegível: {exc}") from exc
        return held

    def closes(self, since):
        """Fechos gravados pela base de dados desde `since`, por dia."""
        params = [("select", CLOSE_COLUMNS), ("day", f"gte.{since.isoformat()}"), ("order", "day.asc")]
        found = {}
        for row in self.client.select("market_closes", params):
            try:
                day = date.fromisoformat(row["day"])
                instruments, held = [], {}
                for item in row["instruments"]:
                    if item["asset_type"] not in ASSET_TYPES:
                        raise ValueError("tipo desconhecido")
                    kind = "class" if item["asset_type"] == "asset" and item.get("is_share_class") else item["asset_type"]
                    inst = _instrument(item, kind)
                    instruments.append(inst)
                    held[inst.key] = int(item["held_shares"])
                    if held[inst.key] < 0:
                        raise ValueError("shares negativas")
                if day in found or not instruments:
                    raise ValueError("fecho repetido ou vazio")
                found[day] = Close(parse_timestamp(row["snapshot_at"]), row["origin"], instruments, held)
            except (KeyError, ValueError, TypeError) as exc:
                raise ValidationError(f"Fecho de mercado ilegível: {exc}") from exc
        return found

    def dividend_policies(self):
        rows = self.client.select("dividends", [("select", DIVIDEND_COLUMNS), ("order", "code.asc,asset_type.asc")])
        policies, classes = [], self.class_codes()
        try:
            for row in rows:
                policies.append({
                    "code": str(row["code"]),
                    "asset_type": db_type(str(row["asset_type"]), str(row["code"]), classes),
                    "percentage": to_decimal(row["percentage"]),
                    "distribution_days": int(row["distribution_days"]),
                    "next_distribution": _stamp(row.get("next_distribution")),
                    "last_distribution": _stamp(row.get("last_distribution")),
                })
        except (KeyError, ValueError, TypeError) as exc:
            raise ValidationError(f"Política de dividendos ilegível: {exc}") from exc
        return policies

    def dividend_payouts(self, start, end):
        """Pagamentos de dividendos pagos em [start, end), em ordem determinística."""
        params = [
            ("select", PAYOUT_COLUMNS),
            ("paid_at", f"gte.{format_utc_seconds(start)}"),
            ("paid_at", f"lt.{format_utc_seconds(end)}"),
            ("order", "paid_at.asc,id.asc"),
        ]
        classes = self.class_codes()
        return [dict(r, asset_type=db_type(r.get("asset_type"), r.get("code"), classes)) for r in self.client.select("dividend_payouts", params)]

    def taxes(self):
        rows = self.client.select("server_taxes", [("select", TAX_COLUMNS)])
        if not rows:
            return None
        if len(rows) > 1:
            raise ValidationError("server_taxes devolveu mais de uma linha: os impostos em vigor são ambíguos.")
        row = rows[0]
        try:
            return {
                "loan_interest_pct": None if row["juros"] is None else to_decimal(row["juros"]),
                "income_tax_pct": None if row["income"] is None else to_decimal(row["income"]),
                "vat_pct": None if row["iva"] is None else to_decimal(row["iva"]),
                "last_changed": _stamp(row.get("last_changed")),
            }
        except (KeyError, ValueError) as exc:
            raise ValidationError(f"Impostos ilegíveis: {exc}") from exc
