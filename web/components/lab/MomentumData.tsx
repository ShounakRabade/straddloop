'use client';
import { useId, useState } from 'react';
import { parseMomentumExport, refused, type MomentumDataset } from '@/lib/momentumExport';

/** Source choice, file import, the validator's report and the refusal for Strategy 05. */
export function MomentumData(props: {
  source: 'synthetic' | 'imported'; setSource: (s: 'synthetic' | 'imported') => void;
  data: MomentumDataset | null; setData: (d: MomentumDataset | null) => void; force: boolean; setForce: (v: boolean) => void;
}) {
  const { source, setSource, data, setData, force, setForce } = props;
  const [err, setErr] = useState<string | null>(null);
  const id = useId();
  const pick = async (f: File | undefined | null) => {
    if (!f) return;
    setErr(null);
    try { const d = parseMomentumExport(await f.text(), f.name); setData(d); setForce(false); setSource('imported'); }
    catch (e) { setErr((e as Error).message); }
  };
  const bad = data ? data.report.checks.filter((c) => c.level === 'FAIL' || c.level === 'WARN') : [];
  return (
    <>
      <fieldset className="f" style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
        <div className="f-top"><legend className="f-label" style={{ padding: 0, float: 'left' }}>Source</legend></div>
        <div className="seg2">
          <label><input type="radio" name="mom-source" checked={source === 'synthetic'} onChange={() => setSource('synthetic')} /><span>Synthetic model</span></label>
          <label><input type="radio" name="mom-source" checked={source === 'imported'} disabled={!data} onChange={() => setSource('imported')} /><span>Imported dataset</span></label>
        </div>
      </fieldset>
      <div className="f">
        <label className="qlink" style={{ cursor: 'pointer' }} htmlFor={id}>{data ? 'Replace the dataset file' : 'Import a validated dataset (.json)'}</label>
        <input id={id} type="file" accept=".json,application/json" className="sr" onChange={(e) => { pick(e.target.files?.[0]); e.target.value = ''; }} />
        <div className="f-meta">Made on your computer by <code>momentum_cli --export-dataset</code>, which checks the data first and writes its report into the file. Nothing is uploaded; the file stays in this browser tab.</div>
      </div>
      {err && <p className="sec-err" role="alert">{err}</p>}
      {data && (
        <div className="f" data-kind="mom-report">
          <div className="f-top"><span className="f-label">{data.label}</span></div>
          <div className="f-meta">{data.stocks} stocks · {data.days} trading days · {data.first} to {data.last} · data check <b>{data.report.verdict}</b>{data.report.verdict === 'FAIL' && force ? ' · DATA FLAGGED' : ''}</div>
          {bad.length > 0 && <ul className="f-meta" style={{ margin: '6px 0 0', paddingLeft: 18 }}>{bad.slice(0, 12).map((c, i) => <li key={i}><b>{c.level}</b> {c.check}: {c.detail}</li>)}{bad.length > 12 && <li>and {bad.length - 12} more in the file</li>}</ul>}
          {data.report.verdict === 'FAIL' && (
            <>
              <p className="sec-err" role="alert">The Python validator failed this data, so backtests on it are refused.</p>
              <label className="f-meta" style={{ display: 'block' }}><input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} /> Run anyway. Every result is then labelled DATA FLAGGED. Do not rely on it.</label>
            </>
          )}
          <button type="button" className="qlink" onClick={() => { setData(null); setSource('synthetic'); setForce(false); }}>Remove the dataset</button>
        </div>
      )}
    </>
  );
}
