"use client";

import { useMemo, useState } from "react";
import { MovementList, ResourcePicker, ScrollRegion, resName } from "@/components/resources";
import { Badge, Button, EmptyState, ErrorState, InlineError, Loading, PageHeader, Panel, ProvTag, SimulatedNote, cx } from "@/components/ui/primitives";
import { api, useMutation, useResource, useRole } from "@/lib/api";
import { fmt, hoursLabel } from "@/lib/format";
import type { InventoryRow, Location } from "@/lib/types";

/** Optional storage space at a site, in load units. Only an entered value constrains the optimiser. */
function StorageCapacity({ locId }: { locId: string }) {
  const { data } = useResource<Location[]>("/v1/locations");
  const role = useRole();
  const canEdit = role === "coordinator" || role === "admin";
  const loc = data?.find((x) => x.id === locId);
  const [draft, setDraft] = useState("");
  const m = useMutation((v: number | null) => api(`/v1/locations/${locId}/storage-capacity`,
    { method: "PUT", body: { storage_capacity_units: v }, ifMatch: loc?.version }));
  if (!loc) return null;
  if (loc.kind === "street") return <p className="text-xs text-fg-muted">Street sites hold no stock, so they have no storage limit.</p>;
  const cur = loc.storage_capacity_units ?? null;
  return (
    <div className="space-y-2 text-sm">
      <p className="text-fg-muted">{cur == null ? "Not entered: the optimiser does not limit what this site can receive."
        : `${fmt(cur)} load units (1 = one folded blanket). The optimiser never sends more than the free space left after stock on hand, confirmed incoming and in transit.`}</p>
      {canEdit && (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); const v = Number(draft); if (v > 0) m.run(v).then(() => setDraft("")); }}>
          <label htmlFor="storage-cap" className="text-xs text-fg-muted">Verified storage (load units)
            <input id="storage-cap" type="number" min={1} step="any" value={draft} onChange={(e) => setDraft(e.target.value)}
              className="num mt-1 block h-8 w-36 rounded-md border border-line-strong bg-ink px-2 text-sm text-fg" />
          </label>
          <Button size="sm" type="submit" pending={m.pending} disabled={!(Number(draft) > 0)}>Save</Button>
          {cur != null && <Button size="sm" type="button" variant="ghost" pending={m.pending} onClick={() => m.run(null)}>Clear</Button>}
        </form>
      )}
      <InlineError error={m.error} />
    </div>
  );
}

export default function InventoryPage() {
  const [res, setRes] = useState("");
  const [loc, setLoc] = useState("");
  const { data, error, reload } = useResource<InventoryRow[]>("/v1/inventory");
  const sites = useMemo(() => [...new Map((data ?? []).map((r) => [r.location_id, r.location_name])).entries()], [data]);
  const rows = useMemo(() => (data ?? []).filter((r) => (!res || r.resource_id === res) && (!loc || r.location_id === loc)), [data, res, loc]);
  const q = `${loc ? `&location_id=${loc}` : ""}`;

  if (error) return <ErrorState error={error} retry={reload} />;
  return (
    <>
      <PageHeader title="Inventory"
        lede="Stock of every resource at every shelter and collection point. Usable = on hand − damaged − reserved for approved dispatches. Stale or unverified counts are shown but never allocated." />
      {!data ? <Loading rows={8} /> : !data.length ? (
        <EmptyState title="No stock records in this data mode">Record a count to start the ledger for a site.</EmptyState>
      ) : (
        <div className="grid gap-4 2xl:grid-cols-[1fr_360px]">
          <Panel title="Stock by site and resource" bodyClassName="p-0"
            action={
              <div className="flex flex-wrap items-center gap-3">
                <ResourcePicker value={res} onChange={setRes} includeAll id="inv-resource" />
                <label htmlFor="inv-site" className="flex items-center gap-1.5 text-xs text-fg-muted">Site
                  <select id="inv-site" value={loc} onChange={(e) => setLoc(e.target.value)} className="h-7 rounded-md border border-line-strong bg-ink px-2 text-xs text-fg">
                    <option value="">All sites</option>
                    {sites.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
                  </select>
                </label>
              </div>
            }>
            {data.some((r) => r.simulated) && <div className="px-4 pt-3"><SimulatedNote>Counts for all eight resources are from the pilot dataset.</SimulatedNote></div>}
            <ScrollRegion tall={rows.length > 20}><table className="mt-2 w-full min-w-[900px] text-sm">
              <caption className="sr-only">Inventory per site, resource and size with condition, reservations, incoming stock and provenance</caption>
              <thead className="text-left text-xs text-fg-muted">
                <tr className="border-b border-line">
                  <th className="px-4 py-2 font-normal">Site</th><th className="px-3 py-2 font-normal">Resource</th><th className="px-3 py-2 font-normal">Size</th>
                  <th className="px-3 py-2 text-right font-normal">On hand</th><th className="px-3 py-2 text-right font-normal">Damaged</th>
                  <th className="px-3 py-2 text-right font-normal">Reserved</th><th className="px-3 py-2 text-right font-normal">Usable</th>
                  <th className="px-3 py-2 text-right font-normal">Incoming</th><th className="px-3 py-2 text-right font-normal">In transit to site</th>
                  <th className="px-4 py-2 font-normal">Count</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className="border-b border-line last:border-0">
                    <td className="px-4 py-2">{r.location_name}<span className="block text-2xs text-fg-faint">{r.location_id}</span></td>
                    <td className="px-3 py-2">{resName(r.resource_id)}</td>
                    <td className="px-3 py-2 text-fg-muted">{r.size === "ALL" ? "—" : r.size}</td>
                    <td className="num px-3 py-2 text-right">{fmt(r.on_hand)}</td>
                    <td className={cx("num px-3 py-2 text-right", r.quarantined ? "text-amber" : "text-fg-muted")}>{r.quarantined}</td>
                    <td className="num px-3 py-2 text-right text-fg-muted">{r.reserved + r.legacy_reserved}</td>
                    <td className="num px-3 py-2 text-right font-medium">{fmt(r.usable)}</td>
                    <td className="num px-3 py-2 text-right text-fg-muted">{r.incoming_confirmed || "—"}</td>
                    <td className="num px-3 py-2 text-right text-fg-muted">{r.in_transit_inbound || "—"}</td>
                    <td className="px-4 py-2"><span className="flex items-center gap-2"><ProvTag p={r.provenance} title={hoursLabel(r.age_hours)} />
                      {!r.available_for_allocation && r.usable > 0 && <Badge tone="muted" title="Only verified, fresh counts can be allocated">not allocatable</Badge>}</span></td>
                  </tr>
                ))}
              </tbody>
            </table></ScrollRegion>
            {!rows.length && <p className="p-4 text-sm text-fg-muted">No records match these filters.</p>}
          </Panel>
          <Panel title="Movement history" description={loc ? `Ledger events at ${loc}` : "Every reservation, dispatch, receipt, return, loss, issue and count. Events are never edited."}>
            <MovementList query={q} />
          </Panel>
          {loc && <Panel title="Storage capacity" description="PLANNING ASSUMPTION — NOT AN OFFICIAL STANDARD. Enter only a measured figure.">
            <StorageCapacity locId={loc} />
          </Panel>}
        </div>
      )}
    </>
  );
}
