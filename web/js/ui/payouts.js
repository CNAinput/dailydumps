// Pagamentos de dividendos: etiquetas e o bloco de um pagamento, na página do dia e na pesquisa.
import { h, uniqueId } from "../dom.js";
import { NA, fmtClock, fmtCoins, fmtDate, fmtInt, fmtNumber, parseUtc } from "../format.js";
import { PAYEE_LABELS, lookup } from "../model.js";
import { chip, instrumentLink, kvList, typeChip } from "./blocks.js";
import { createTable } from "./table.js";

export const PAYOUT_NOTE =
  "Cada pagamento distribui uma percentagem do saldo da tesouraria por todas as shares detidas, em proporção, " +
  "com cada parcela arredondada ao cêntimo. Por isso o total pago pode ficar uns cêntimos abaixo do valor a distribuir.";

export function payeeChip(kind) {
  return h("span", { class: ["chip", "chip-" + kind] }, PAYEE_LABELS[kind] || kind);
}

export function originChip(origin) {
  return origin === "reconstruction"
    ? chip("Reconstituído", "info", "Registado depois do pagamento, a partir do registo de auditoria do bot.")
    : chip("Registado pelo bot", "ok", "Registado pelo bot no momento do pagamento.");
}

export function shareOf(shares, total) {
  return total > 0 ? (shares / total) * 100 : NaN;
}

export function shareText(value) {
  return Number.isFinite(value) ? fmtNumber(value, 2) + " %" : NA;
}

export function paidClock(payout) {
  const ms = parseUtc(payout.paid_at);
  return Number.isFinite(ms) ? fmtClock(ms, true) : NA;
}

// Um pagamento: os valores da tesouraria e a tabela do que recebeu cada beneficiário.
export function payoutBlock(payout, catalog, date) {
  const instrument = lookup(catalog, payout.code, payout.asset_type);
  const id = uniqueId("pagamento");
  const table = createTable({
    caption: "Pagamento de " + payout.code + " em " + fmtDate(date) + ": beneficiário, tipo, shares e valor recebido",
    sort: { key: "valor", dir: "desc" },
    columns: [
      { key: "beneficiario", label: "Beneficiário", header: true, value: (row) => row.beneficiary, render: (row) => row.beneficiary },
      { key: "tipo", label: "Conta", value: (row) => PAYEE_LABELS[row.kind] || row.kind, render: (row) => payeeChip(row.kind) },
      { key: "shares", label: "Shares", num: true, value: (row) => row.shares, render: (row) => fmtInt(row.shares) },
      {
        key: "percentagem", label: "% das shares", num: true,
        value: (row) => shareOf(row.shares, payout.total_shares), render: (row) => shareText(shareOf(row.shares, payout.total_shares)),
      },
      { key: "valor", label: "Recebeu", num: true, value: (row) => row.amount, render: (row) => fmtCoins(row.amount) },
    ],
  });
  table.update(payout.payments);
  return h(
    "section",
    { class: "payout", "aria-labelledby": id },
    h("h3", { id, class: "block-title" }, instrumentLink(instrument), " ", typeChip(instrument), " ", originChip(payout.origin)),
    kvList([
      ["Pago às", paidClock(payout) + " (hora de Lisboa)"],
      ["% do saldo da tesouraria", fmtNumber(payout.percentage, 0, 2) + " %"],
      ["Valor a distribuir", fmtCoins(payout.pool)],
      ["Total pago", fmtCoins(payout.total_paid)],
      ["Beneficiários", fmtInt(payout.beneficiaries)],
      ["Média por beneficiário", fmtCoins(payout.average)],
      ["Shares na divisão", fmtInt(payout.total_shares)],
    ]),
    table.el,
  );
}
