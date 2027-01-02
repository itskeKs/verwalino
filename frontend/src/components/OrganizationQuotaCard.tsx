import { Notice } from "./ui/notice";
import { useEffect, useState } from "react";
import { getOrganizationQuota } from "../api/endpoints";
import type { OrganizationQuota } from "../api/types";
import { Card, CardContent, CardHeader } from "./ui/card";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";
import { useDeploymentMode } from "../auth/useDeploymentMode";
import { formatUploadLimit } from "../lib/uploads";

export function OrganizationQuotaCard() {
  const { mode } = useDeploymentMode();
  const [quota, setQuota] = useState<OrganizationQuota | null>(null);
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (mode !== "hosted") return;
    let cancelled = false;
    getOrganizationQuota().then(value => {
      if (!cancelled) setQuota(value);
    }).catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [mode, revision]);
  if (mode !== "hosted" || quota?.plan === "unlimited") return null;
  const rows = quota ? [
    { label: "Speicher", usage: quota.usage.storage_bytes, limit: quota.limits.storage_bytes, format: formatUploadLimit },
    { label: "Objekte", usage: quota.usage.properties, limit: quota.limits.properties, format: (n: number) => n.toLocaleString("de-DE") },
    { label: "Einheiten", usage: quota.usage.units, limit: quota.limits.units, format: (n: number) => n.toLocaleString("de-DE") },
  ] : [];
  const nearLimit = rows.some(row => row.limit !== null && row.usage >= row.limit * 0.9);
  return <Card className="grid gap-4 [&>*]:!my-0" role="region" aria-labelledby="organization-quota-title">
    <CardHeader className="pb-0 [&>*]:!my-0"><h2 id="organization-quota-title" className="text-base font-semibold">Kontingent</h2></CardHeader>
    <CardContent className="grid gap-4 [&>*]:!my-0">
      {failed ? <Notice tone="error"><div className="actions">
        <span>Kontingent nicht verfügbar.</span>
        <Button variant="outline" onClick={() => { setFailed(false); setRevision(n => n + 1); }}>Erneut laden</Button>
      </div></Notice> : !quota ? <p role="status">Kontingent wird geladen …</p> : <>
        <dl className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          {rows.map(row => <div key={row.label} className="min-w-0 grid gap-2 [&>*]:!my-0">
            <dt className="text-sm text-muted-foreground">{row.label}</dt>
            <dd className="flex flex-wrap items-center gap-2 tabular-nums">
              <span>{row.format(row.usage)} / {row.limit === null ? "—" : row.format(row.limit)}</span>
              {row.limit !== null && row.usage >= row.limit * 0.9 && <Badge tone="warning">Fast ausgeschöpft</Badge>}
            </dd>
          </div>)}
        </dl>
        {nearLimit && <Notice tone="warning">Ihr Kontingent ist zu mindestens 90 % belegt.</Notice>}
      </>}
    </CardContent>
  </Card>;
}
