/* Sensitive Data Protection: inspect text, de-identify it, inspect templates, and Cloud Storage inspection jobs. */
import { useState } from "react";
import { Alert, Button, Chip, Stack, Tab, Tabs, TextField, Typography } from "@mui/material";
import RefreshIcon from "@mui/icons-material/esm/Refresh.js";
import { useAsync } from "../../../../common/useAsync.js";
import { useNotify } from "../../../../common/notify.jsx";
import ResourceTable from "../../../kit/ResourceTable.jsx";
import FormDialog from "../../../kit/FormDialog.jsx";
import { PageHeader } from "../../../kit/common.jsx";
import { CapabilityContainer } from "../../../kit/Capability.jsx";
import { useProject } from "../../../project.js";
import * as api from "./api.js";

const SAMPLE = "Contact ann@example.com or (415) 555-2671. Card 4111111111111111, SSN 123-45-6789.";
const LK = { VERY_LIKELY: "error", LIKELY: "warning", POSSIBLE: "default" };
const TABS = ["inspect", "deidentify", "templates", "jobs", "profiles"];

export default function Dlp({ query }) {
  const tab = TABS.includes(query.tab) ? query.tab : "inspect";
  const project = useProject();
  const notify = useNotify();
  const [text, setText] = useState(SAMPLE);
  const [minLikelihood, setMin] = useState("POSSIBLE");
  const [found, setFound] = useState(null);
  const [out, setOut] = useState(null);
  const [mode, setMode] = useState("replaceWithInfoTypeConfig");
  const tpls = useAsync(api.listInspectTemplates, [project]);
  const jobs = useAsync(api.listJobs, [project]);
  const trig = useAsync(api.listTriggers, [project]);
  const cfgs = useAsync(api.listDiscoveryConfigs, [project]);
  const tprof = useAsync(api.listTableProfiles, [project]);
  const cprof = useAsync(api.listColumnProfiles, [project]);
  const fprof = useAsync(api.listFileStoreProfiles, [project]);
  const [dlg, setDlg] = useState(null);
  const [fnd, setFnd] = useState(null);
  const reload = () => { tpls.reload(); jobs.reload(); trig.reload(); cfgs.reload(); tprof.reload(); cprof.reload(); fprof.reload(); };
  const act = async (fn, msg) => { try { await fn(); notify.success(msg); } catch (e) { notify.error(e.message); } reload(); };
  const run = async (fn) => { try { await fn(); } catch (e) { notify.error(e.message); } };
  const cfg = () => ({ includeQuote: true, minLikelihood });
  const prim = () => (mode === "characterMaskConfig" ? { characterMaskConfig: { maskingCharacter: "#", numberToMask: 0 } } : mode === "redactConfig" ? { redactConfig: {} } : { replaceWithInfoTypeConfig: {} });

  return (
    <>
      <PageHeader title="Sensitive Data Protection" actions={<Button startIcon={<RefreshIcon />} onClick={reload}>Refresh</Button>} />
      <Tabs value={tab} onChange={(_, t) => { location.hash = "#/security/dlp" + (t === "inspect" ? "" : "?tab=" + t); }} sx={{ borderBottom: 1, borderColor: "divider", mb: 2.5 }}>
        <Tab value="inspect" label="Inspect" /><Tab value="deidentify" label="De-identify" /><Tab value="templates" label="Templates" /><Tab value="jobs" label="Jobs and triggers" /><Tab value="profiles" label="Data profiles" />
      </Tabs>
      {(tab === "inspect" || tab === "deidentify") && (
        <Stack spacing={1.5} sx={{ px: 2.5, pb: 2 }}>
          <TextField multiline minRows={5} label="Text" value={text} onChange={(e) => setText(e.target.value)} inputProps={{ "aria-label": "Text to scan" }} />
          <Stack direction="row" spacing={1}>
            <TextField select size="small" label="Minimum likelihood" value={minLikelihood} onChange={(e) => setMin(e.target.value)} SelectProps={{ native: true }} sx={{ minWidth: 200 }}>
              {["POSSIBLE", "LIKELY", "VERY_LIKELY"].map((l) => <option key={l} value={l}>{l}</option>)}
            </TextField>
            {tab === "deidentify" && (
              <TextField select size="small" label="Transformation" value={mode} onChange={(e) => setMode(e.target.value)} SelectProps={{ native: true }} sx={{ minWidth: 220 }}>
                <option value="replaceWithInfoTypeConfig">Replace with infoType</option><option value="characterMaskConfig">Mask characters</option><option value="redactConfig">Redact</option>
              </TextField>)}
            {tab === "inspect"
              ? <Button variant="contained" onClick={() => run(async () => setFound((await api.inspect({ value: text }, cfg())).result.findings || []))}>Inspect</Button>
              : <Button variant="contained" onClick={() => run(async () => setOut(await api.deidentify({ value: text }, { infoTypeTransformations: { transformations: [{ primitiveTransformation: prim() }] } }, cfg())))}>De-identify</Button>}
          </Stack>
        </Stack>)}
      {tab === "inspect" && (
        <CapabilityContainer id="gcp.dlp.inspect" title="Findings">
          <ResourceTable resourceName="findings" items={found || []} loading={false} rowKey={(x) => x.findingId}
            columns={[
              { id: "t", header: "InfoType", cell: (x) => x.infoType.name },
              { id: "l", header: "Likelihood", cell: (x) => <Chip size="small" color={LK[x.likelihood]} label={x.likelihood} /> },
              { id: "q", header: "Quote", cell: (x) => <code>{x.quote}</code> },
              { id: "r", header: "Range", cell: (x) => `${x.location.codepointRange.start}-${x.location.codepointRange.end}` },
            ]}
            empty={<Typography variant="body2" color="text.secondary">{found ? "No sensitive data found." : "Run an inspection to see findings."}</Typography>} />
        </CapabilityContainer>)}
      {tab === "deidentify" && (
        <CapabilityContainer id="gcp.dlp.deidentify" title="Result">
          {out ? <Stack spacing={1} sx={{ px: 2.5 }}><Alert severity="success" icon={false}><code>{out.item.value}</code></Alert>
            <Typography variant="caption">Transformed {out.overview.transformedBytes} bytes in {out.overview.transformationSummaries.length} summaries.</Typography></Stack>
            : <Typography variant="body2" color="text.secondary" sx={{ px: 2.5 }}>De-identify the text to see the result.</Typography>}
        </CapabilityContainer>)}
      {tab === "templates" && (
        <CapabilityContainer id="gcp.dlp.templates" title="Inspect templates">
          <Stack direction="row" sx={{ px: 2.5, pb: 1 }}><Button variant="contained" onClick={() => setDlg("template")}>Create inspect template</Button></Stack>
          <ResourceTable resourceName="inspect templates" items={tpls.data || []} loading={tpls.loading} error={tpls.error} onRetry={tpls.reload} rowKey={(x) => x.name}
            columns={[
              { id: "n", header: "Name", cell: (x) => x.name.split("/").pop() },
              { id: "d", header: "Display name", cell: (x) => x.displayName || "-" },
              { id: "i", header: "InfoTypes", cell: (x) => (x.inspectConfig?.infoTypes || []).map((i) => i.name).join(", ") || "all built-in" },
              { id: "a", header: "Actions", cell: (x) => <Button size="small" color="error" onClick={() => act(() => api.deleteTemplate(x.name), "Template deleted")}>Delete</Button> },
            ]} />
        </CapabilityContainer>)}
      {tab === "jobs" && (
        <CapabilityContainer id="gcp.dlp.jobs" title="Inspection and risk analysis jobs">
          <Stack direction="row" spacing={1} sx={{ px: 2.5, pb: 1 }}><Button variant="contained" onClick={() => setDlg("job")}>Create inspection job</Button><Button onClick={() => setDlg("risk")}>Create risk analysis job</Button></Stack>
          <ResourceTable resourceName="jobs" items={jobs.data || []} loading={jobs.loading} error={jobs.error} onRetry={jobs.reload} rowKey={(x) => x.name}
            columns={[
              { id: "n", header: "Job", cell: (x) => x.name.split("/").pop() },
              { id: "k", header: "Type", cell: (x) => x.type },
              { id: "s", header: "State", cell: (x) => <Chip size="small" label={x.state} /> },
              { id: "b", header: "Processed bytes", cell: (x) => x.inspectDetails?.result?.processedBytes },
              { id: "t", header: "Findings by infoType", cell: (x) => (x.inspectDetails?.result?.infoTypeStats || []).map((s) => `${s.infoType.name}: ${s.count}`).join(", ") || "none" },
              { id: "a", header: "Actions", cell: (x) => <Stack direction="row" spacing={0.5}>
                <Button size="small" onClick={() => run(async () => setFnd({ job: x.name, items: await api.jobFindings(x.name) }))}>Findings</Button>
                {x.state === "ACTIVE" && <Button size="small" onClick={() => act(() => api.finishJob(x.name), "Hybrid job finished")}>Finish</Button>}
                <Button size="small" color="error" onClick={() => act(() => api.deleteJob(x.name), "Job deleted")}>Delete</Button></Stack> },
            ]} />
          {fnd && <Stack sx={{ px: 2.5, pt: 1.5 }} spacing={0.5}><Typography variant="subtitle2">Findings of {fnd.job.split("/").pop()}</Typography>
            {fnd.items.map((f, i) => <Typography key={i} variant="body2"><code>{f.infoType.name}</code> {f.likelihood} in {f.resourceName} at byte {f.location.byteRange.start}{f.quote ? ` : ${f.quote}` : ""}</Typography>)}
            {!fnd.items.length && <Typography variant="body2" color="text.secondary">No findings.</Typography>}</Stack>}
          <Typography variant="subtitle2" sx={{ px: 2.5, pt: 2 }}>Job triggers</Typography>
          <ResourceTable resourceName="job triggers" items={trig.data || []} loading={trig.loading} error={trig.error} onRetry={trig.reload} rowKey={(x) => x.name}
            columns={[
              { id: "n", header: "Trigger", cell: (x) => x.name.split("/").pop() },
              { id: "s", header: "Status", cell: (x) => x.status },
              { id: "a", header: "Actions", cell: (x) => <Stack direction="row" spacing={0.5}>
                <Button size="small" onClick={() => act(() => api.activateTrigger(x.name), "Trigger ran a job")}>Run now</Button>
                <Button size="small" color="error" onClick={() => act(() => api.deleteTrigger(x.name), "Trigger deleted")}>Delete</Button></Stack> },
            ]} />
        </CapabilityContainer>)}
      {tab === "profiles" && (
        <CapabilityContainer id="gcp.dlp.profiles" title="Data profiles">
          <Stack direction="row" sx={{ px: 2.5, pb: 1 }}><Button variant="contained" onClick={() => setDlg("discovery")}>Create discovery configuration</Button></Stack>
          <ResourceTable resourceName="discovery configurations" items={cfgs.data || []} loading={cfgs.loading} error={cfgs.error} onRetry={cfgs.reload} rowKey={(x) => x.name}
            columns={[
              { id: "n", header: "Configuration", cell: (x) => x.name.split("/").pop() },
              { id: "s", header: "Status", cell: (x) => <Chip size="small" label={x.status} /> },
              { id: "r", header: "Last run", cell: (x) => x.lastRunTime || "-" },
              { id: "a", header: "Actions", cell: (x) => <Stack direction="row" spacing={0.5}>
                <Button size="small" onClick={() => act(() => api.setDiscoveryStatus(x.name, x.status === "RUNNING" ? "PAUSED" : "RUNNING"), "Status updated")}>{x.status === "RUNNING" ? "Pause" : "Resume"}</Button>
                <Button size="small" color="error" onClick={() => act(() => api.deleteDiscoveryConfig(x.name), "Configuration deleted")}>Delete</Button></Stack> },
            ]} />
          <Typography variant="subtitle2" sx={{ px: 2.5, pt: 2 }}>Table profiles</Typography>
          <ResourceTable resourceName="table profiles" items={tprof.data || []} loading={tprof.loading} error={tprof.error} onRetry={tprof.reload} rowKey={(x) => x.name}
            columns={[
              { id: "t", header: "Table", cell: (x) => `${x.datasetId}.${x.tableId}` },
              { id: "s", header: "Sensitivity", cell: (x) => x.sensitivityScore?.score },
              { id: "i", header: "Predicted infoTypes", cell: (x) => (x.predictedInfoTypes || []).map((i) => `${i.infoType.name} ${i.estimatedPrevalence}%`).join(", ") || "none" },
              { id: "r", header: "Rows", cell: (x) => x.rowCount },
            ]} />
          <Typography variant="subtitle2" sx={{ px: 2.5, pt: 2 }}>Column profiles</Typography>
          <ResourceTable resourceName="column profiles" items={cprof.data || []} loading={cprof.loading} error={cprof.error} onRetry={cprof.reload} rowKey={(x) => x.name}
            columns={[
              { id: "c", header: "Column", cell: (x) => `${x.tableId}.${x.column}` },
              { id: "i", header: "InfoType", cell: (x) => x.columnInfoType ? `${x.columnInfoType.infoType.name} (${x.columnInfoType.estimatedPrevalence}%)` : "none" },
              { id: "s", header: "Sensitivity", cell: (x) => x.sensitivityScore?.score },
              { id: "u", header: "Uniqueness", cell: (x) => x.estimatedUniquenessScore },
            ]} />
          <Typography variant="subtitle2" sx={{ px: 2.5, pt: 2 }}>Cloud Storage profiles</Typography>
          <ResourceTable resourceName="Cloud Storage profiles" items={fprof.data || []} loading={fprof.loading} error={fprof.error} onRetry={fprof.reload} rowKey={(x) => x.name}
            columns={[
              { id: "b", header: "Bucket", cell: (x) => x.fileStorePath },
              { id: "s", header: "Sensitivity", cell: (x) => x.sensitivityScore?.score },
              { id: "i", header: "InfoTypes", cell: (x) => (x.fileStoreInfoTypeSummaries || []).map((i) => i.infoType.name).join(", ") || "none" },
            ]} />
        </CapabilityContainer>)}
      <FormDialog open={dlg === "discovery"} title="Create discovery configuration" submitLabel="Create"
        fields={[{ key: "id", label: "Configuration ID" }, { key: "bq", label: "BigQuery dataset regex (empty = all tables)", default: "" }, { key: "bucket", label: "Cloud Storage bucket (empty = none)", default: "" }]}
        onClose={(ok) => { setDlg(null); if (ok) reload(); }}
        onSubmit={(v) => api.createDiscoveryConfig(v.id, [
          ...(v.bq !== undefined && (v.bq || !v.bucket) ? [{ bigQueryTarget: { filter: v.bq ? { tables: { includeRegexes: { patterns: [{ datasetIdRegex: v.bq }] } } } : { otherTables: {} } } }] : []),
          ...(v.bucket ? [{ cloudStorageTarget: { filter: { cloudStorageResourceReference: { bucketName: v.bucket } } } }] : [])])} />
      <FormDialog open={dlg === "risk"} title="Create risk analysis job" submitLabel="Run"
        fields={[{ key: "id", label: "Job ID" }, { key: "table", label: "BigQuery table (project.dataset.table)" }, { key: "quasi", label: "Quasi-identifier columns (comma separated)" },
          { key: "sens", label: "Sensitive column (empty = k-anonymity, set = l-diversity)", default: "" }]}
        onClose={(ok) => { setDlg(null); if (ok) reload(); }}
        onSubmit={(v) => api.createRiskJob(v.id, v.sens ? "l" : "k", v.table, v.quasi, v.sens)} />
      <FormDialog open={dlg === "template"} title="Create inspect template" submitLabel="Create"
        fields={[{ key: "id", label: "Template ID" }, { key: "name", label: "Display name" }, { key: "types", label: "InfoTypes (comma separated, empty = all)", default: "EMAIL_ADDRESS,CREDIT_CARD_NUMBER" }]}
        onClose={(ok) => { setDlg(null); if (ok) reload(); }}
        onSubmit={(v) => api.createInspectTemplate(v.id, { displayName: v.name, inspectConfig: { infoTypes: v.types.split(",").map((s) => s.trim()).filter(Boolean).map((name) => ({ name })), includeQuote: true } })} />
      <FormDialog open={dlg === "job"} title="Create inspection job" submitLabel="Run"
        fields={[{ key: "id", label: "Job ID" }, { key: "url", label: "Source", default: "gs://my-bucket/*", helper: "gs://bucket/prefix* (Cloud Storage) or project.dataset.table (BigQuery) in the simulator" }]}
        onClose={(ok) => { setDlg(null); if (ok) reload(); }}
        onSubmit={(v) => api.createJob(v.id, { storageConfig: api.sourceConfig(v.url), inspectConfig: { includeQuote: true } })} />
    </>
  );
}
