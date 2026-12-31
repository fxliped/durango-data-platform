import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { api, isInFlight, type UploadDetail } from "../api/client";
import { ExtractionReview, ExtractionSummary } from "../components/ExtractionReview";
import { StatusBadge } from "../components/StatusBadge";
import { fileKind, formatBytes, formatDate, formatNumber } from "../format";

const PAGE_SIZE = 50;

export function DatasetPage() {
  const id = Number(useParams().id);
  const upload = useQuery({
    queryKey: ["upload", id],
    queryFn: () => api.getUpload(id),
    refetchInterval: (query) =>
      query.state.data && isInFlight(query.state.data.status) ? 1500 : false,
  });

  if (upload.isPending) return <p className="muted">Loading…</p>;
  if (upload.isError) return <p className="error-text">{upload.error.message}</p>;
  const d = upload.data;
  const isImage = d.content_type.startsWith("image/");

  return (
    <>
      <header className="page-header">
        <p className="breadcrumb">
          <Link to="/datasets">Datasets</Link> / {fileKind(d.content_type, d.original_filename)}
        </p>
        <div className="title-row">
          <h1>{d.title}</h1>
          <StatusBadge status={d.status} />
          {d.status === "ready" && <DownloadButton id={d.id} />}
        </div>
        {d.description && <p className="muted">{d.description}</p>}
      </header>

      <dl className="facts">
        <Fact label="Rows" value={d.row_count === null ? "—" : formatNumber(d.row_count)} />
        <Fact label="Columns" value={d.columns.length ? String(d.columns.length) : "—"} />
        <Fact label="Size" value={formatBytes(d.size_bytes)} />
        <Fact label="Uploaded" value={formatDate(d.created_at)} />
      </dl>

      {d.status === "failed" && (
        <section className="panel panel-error">
          <h2>Processing failed</h2>
          <p>{d.error_message ?? "Unknown error"}</p>
        </section>
      )}
      {isInFlight(d.status) && <p className="muted">Preparing your data… this page updates by itself.</p>}
      {d.status === "pending" && (
        <p className="muted">This file hasn't finished uploading. If the upload was interrupted, upload it again.</p>
      )}

      {d.status === "needs_review" && <ExtractionReview id={d.id} />}
      {d.status === "ready" && isImage && (
        <>
          <ImageView id={d.id} />
          <ExtractionSummary id={d.id} />
        </>
      )}
      {/* an image's table, once a person approved it, is data like any CSV */}
      {d.status === "ready" && (!isImage || d.columns.length > 0) && <TableView detail={d} />}
    </>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="fact">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

function TableView({ detail }: { detail: UploadDetail }) {
  const [tab, setTab] = useState<"schema" | "sample">("schema");
  return (
    <section className="panel">
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "schema"} onClick={() => setTab("schema")}>
          Schema
        </button>
        <button role="tab" aria-selected={tab === "sample"} onClick={() => setTab("sample")}>
          Sample data
        </button>
      </div>
      {tab === "schema" ? <SchemaView detail={detail} /> : <SampleView id={detail.id} total={detail.row_count} />}
    </section>
  );
}

function SchemaView({ detail }: { detail: UploadDetail }) {
  const rows = detail.row_count ?? 0;
  return (
    <div className="columns-grid">
      {detail.columns.map((c) => {
        const nullPct = rows && c.null_count !== null ? (c.null_count / rows) * 100 : 0;
        return (
          <div key={c.position} className="column-card">
            <span className="column-name">{c.name}</span>
            <span className="column-type">{c.data_type}</span>
            <div className="fill" title={`${(100 - nullPct).toFixed(1)}% filled`}>
              <div style={{ width: `${100 - nullPct}%` }} />
            </div>
            <span className="muted small">
              {c.null_count ? `${formatNumber(c.null_count)} missing (${nullPct.toFixed(1)}%)` : "No missing values"}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function SampleView({ id, total }: { id: number; total: number | null }) {
  const [offset, setOffset] = useState(0);
  const page = useQuery({
    queryKey: ["preview", id, offset],
    queryFn: () => api.preview(id, PAGE_SIZE, offset),
    placeholderData: (previous) => previous, // keep the old page visible while loading
  });

  if (page.isPending) return <p className="muted">Loading rows…</p>;
  if (page.isError) return <p className="error-text">{page.error.message}</p>;
  const last = Math.min(offset + PAGE_SIZE, total ?? offset + page.data.rows.length);

  return (
    <>
      <div className="table-scroll">
        <table className="table table-data">
          <thead>
            <tr>
              <th className="num">#</th>
              {page.data.columns.map((c) => (
                <th key={c}>{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {page.data.rows.map((row, i) => (
              <tr key={offset + i}>
                <td className="num muted">{offset + i + 1}</td>
                {row.map((cell, j) => (
                  <td key={j} className={cell === null ? "null" : undefined}>
                    {cell === null ? "null" : String(cell)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="pager">
        <span className="muted">
          Rows {formatNumber(offset + 1)}–{formatNumber(last)}
          {total !== null && ` of ${formatNumber(total)}`}
        </span>
        <button className="button button-quiet" disabled={offset === 0} onClick={() => setOffset(offset - PAGE_SIZE)}>
          Previous
        </button>
        <button
          className="button button-quiet"
          disabled={total === null || last >= total}
          onClick={() => setOffset(offset + PAGE_SIZE)}
        >
          Next
        </button>
      </div>
    </>
  );
}

function ImageView({ id }: { id: number }) {
  const link = useQuery({ queryKey: ["download", id], queryFn: () => api.downloadUrl(id), staleTime: 10 * 60_000 });
  if (!link.data) return null;
  return (
    <section className="panel image-frame">
      <img src={link.data.url} alt="" />
    </section>
  );
}

function DownloadButton({ id }: { id: number }) {
  // fetch a fresh presigned link on click (they expire after 15 minutes)
  const download = async () => {
    window.location.href = (await api.downloadUrl(id)).url;
  };
  return (
    <button className="button button-quiet" onClick={() => void download()}>
      Download
    </button>
  );
}
