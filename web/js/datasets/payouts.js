// Pesquisa de pagamentos de dividendos: o que recebeu cada beneficiário e o resumo de cada pagamento.
import { loadPayouts } from "../api.js";
import { PAYOUTS_FIRST_DAY, SNAPSHOTS_MAX_DAYS, TICKS_CONCURRENCY } from "../config.js";
import { loadCore } from "../core.js";
import { h } from "../dom.js";
import { fmtCoins, fmtDate, fmtInt, fmtNumber, isDate, normalizeText, roundHalfUp } from "../format.js";
import { PAYEE_LABELS, PAYEE_OPTIONS, lookup } from "../model.js";
import { dayLink, instrumentLink, typeChip } from "../ui/blocks.js";
import { InputError, mapLimit } from "../ui/explorer.js";
import { PAYOUT_NOTE, originChip, paidClock, payeeChip, shareOf, shareText } from "../ui/payouts.js";
import { settle } from "../ui/states.js";
import { createTable } from "../ui/table.js";

// Resumo de cada pagamento que aparece nos resultados.
function payoutsTable(refs) {
  const table = createTable({
    caption: "Pagamentos de dividendos: valor distribuído, total pago, beneficiários e média",
    sort: { key: "data", dir: "desc" },
    columns: [
      { key: "data", label: "Data", header: true, value: (ref) => ref.date + ref.payout.paid_at, render: (ref) => dayLink(ref.date) },
      { key: "instrumento", label: "Instrumento", value: (ref) => ref.instrument.code, render: (ref) => instrumentLink(ref.instrument) },
      { key: "hora", label: "Pago às", value: (ref) => ref.payout.paid_at, render: (ref) => paidClock(ref.payout) },
      {
        key: "percentagem", label: "% do saldo", num: true, value: (ref) => ref.payout.percentage,
        render: (ref) => fmtNumber(ref.payout.percentage, 0, 2) + " %",
      },
      { key: "distribuir", label: "Valor a distribuir", num: true, value: (ref) => ref.payout.pool, render: (ref) => fmtCoins(ref.payout.pool) },
      { key: "pago", label: "Total pago", num: true, value: (ref) => ref.payout.total_paid, render: (ref) => fmtCoins(ref.payout.total_paid) },
      {
        key: "beneficiarios", label: "Beneficiários", num: true, value: (ref) => ref.payout.beneficiaries,
        render: (ref) => fmtInt(ref.payout.beneficiaries),
      },
      { key: "media", label: "Média", num: true, value: (ref) => ref.payout.average, render: (ref) => fmtCoins(ref.payout.average) },
      { key: "origem", label: "Origem", value: (ref) => ref.payout.origin, render: (ref) => originChip(ref.payout.origin) },
    ],
  });
  table.update(refs);
  return table;
}

export const dataset = {
  id: "pagamentos",
  title: "Pesquisa de pagamentos de dividendos",
  caption: "Pagamentos de dividendos: data, instrumento, beneficiário, shares e valor recebido",
  emptyText: "Nenhum pagamento corresponde a estes filtros.",
  defaultSort: { key: "data", dir: "desc" },

  async init(ctx) {
    const core = await loadCore(ctx.signal);
    const days = core.days.filter((day) => day.payouts > 0).map((day) => day.date);
    return { core, days, first: core.dates[0], last: core.dates[core.dates.length - 1] };
  },

  fields: (init) => [
    { name: "q", label: "Instrumento", type: "text", placeholder: "ex.: ACHIP" },
    { name: "b", label: "Beneficiário", type: "text", placeholder: "ex.: KingBJ" },
    { name: "tipo", label: "Tipo de conta", type: "select", options: [["", "Todos"], ...PAYEE_OPTIONS] },
    { name: "de", label: "Desde", type: "date", min: init.first, max: init.last, reload: true },
    { name: "ate", label: "Até", type: "date", min: init.first, max: init.last, reload: true },
  ],

  loadKey: (state) => state.de + "|" + state.ate,

  async load(state, ctx, init, progress) {
    if ((state.de && !isDate(state.de)) || (state.ate && !isDate(state.ate))) {
      throw new InputError("Uma das datas não é válida.");
    }
    const days = init.days.filter((date) => (!state.de || date >= state.de) && (!state.ate || date <= state.ate));
    if (days.length > SNAPSHOTS_MAX_DAYS) {
      throw new InputError("O intervalo tem " + days.length + " dias com pagamentos e o máximo por pesquisa é " + SNAPSHOTS_MAX_DAYS + ".");
    }
    const results = await mapLimit(days, TICKS_CONCURRENCY, (date) => settle(loadPayouts(date, ctx.signal)), progress);
    const rows = [];
    const failures = [];
    results.forEach((result, index) => {
      if (result.error) {
        failures.push(days[index]);
        return;
      }
      for (const payout of result.value.payouts) {
        const ref = {
          id: days[index] + "|" + payout.code + "|" + payout.asset_type + "|" + payout.paid_at,
          date: days[index],
          payout,
          instrument: lookup(init.core.catalog, payout.code, payout.asset_type),
        };
        for (const payment of payout.payments) {
          rows.push({
            ref,
            date: ref.date,
            instrument: ref.instrument,
            payee: payment.beneficiary,
            kind: payment.kind,
            shares: payment.shares,
            share: shareOf(payment.shares, payout.total_shares),
            amount: payment.amount,
          });
        }
      }
    });
    if (rows.length === 0 && failures.length > 0) throw new Error("Não foi possível carregar nenhum ficheiro de pagamentos.");
    return { rows, failures, available: init.days.length };
  },

  columns: () => [
    { key: "data", label: "Data", header: true, value: (row) => row.date + row.ref.payout.paid_at, render: (row) => dayLink(row.date) },
    { key: "instrumento", label: "Instrumento", value: (row) => row.instrument.code, render: (row) => instrumentLink(row.instrument) },
    { key: "tipo", label: "Tipo", value: (row) => row.instrument.label, render: (row) => typeChip(row.instrument) },
    { key: "beneficiario", label: "Beneficiário", value: (row) => row.payee, render: (row) => row.payee },
    { key: "natureza", label: "Tipo de conta", value: (row) => PAYEE_LABELS[row.kind] || row.kind, render: (row) => payeeChip(row.kind) },
    { key: "shares", label: "Shares", num: true, value: (row) => row.shares, render: (row) => fmtInt(row.shares) },
    { key: "percentagem", label: "% das shares", num: true, value: (row) => row.share, render: (row) => shareText(row.share) },
    { key: "valor", label: "Recebeu", num: true, value: (row) => row.amount, render: (row) => fmtCoins(row.amount) },
  ],

  rows(data, state) {
    const instrument = normalizeText(state.q.trim());
    const payee = normalizeText(state.b.trim());
    return data.rows.filter((row) => {
      if (instrument && !row.instrument.searchText.includes(instrument)) return false;
      if (payee && !normalizeText(row.payee).includes(payee)) return false;
      if (state.tipo && row.kind !== state.tipo) return false;
      return true;
    });
  },

  summary(data, rows) {
    if (data.available === 0) {
      return (
        "Ainda não há pagamentos de dividendos arquivados. Só existem a partir de " + fmtDate(PAYOUTS_FIRST_DAY) +
        ", o primeiro dia em que o bot os registou, e só nos dias em que houve pagamentos."
      );
    }
    const payouts = new Set(rows.map((row) => row.ref.id)).size;
    const total = roundHalfUp(rows.reduce((sum, row) => sum + row.amount, 0), 2);
    return (
      fmtInt(rows.length) + (rows.length === 1 ? " recebimento" : " recebimentos") + " em " + fmtInt(payouts) +
      (payouts === 1 ? " pagamento" : " pagamentos") + ", num total de " + fmtCoins(total) + "." +
      (data.failures.length > 0 ? " Não foi possível carregar " + data.failures.map(fmtDate).join(", ") + "." : "")
    );
  },

  extra(data, rows) {
    const refs = [...new Map(rows.map((row) => [row.ref.id, row.ref])).values()];
    if (refs.length === 0) return null;
    const table = payoutsTable(refs);
    return h(
      "section",
      { "aria-labelledby": "pagamentos-titulo" },
      h("h3", { id: "pagamentos-titulo", class: "block-title" }, "Pagamentos incluídos nesta pesquisa"),
      h("p", { class: "muted" }, PAYOUT_NOTE),
      table.el,
    );
  },
};
