import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, type Extraction } from "../api/client";

/** Side-by-side check of a table AI read from an image: edit cells, save, approve. */
export function ExtractionReview({ id }: { id: number }) {
  const extraction = useQuery({ queryKey: ["extraction", id], queryFn: () => api.getExtraction(id) });
  const image = useQuery({ queryKey: ["download", id], queryFn: () => api.downloadUrl(id), staleTime: 10 * 60_000 });

  if (extraction.isPending) return <p className="muted">Loading the extracted table…</p>;
  if (extraction.isError) return <p className="error-text">{extraction.error.message}</p>;

  return (
    <section className="panel review">
      <div className="review-note" role="note">
        <strong>Read by AI: check every value before approving.</strong> AI can misread handwriting and smudged
        numbers. Cells it wasn't sure about are highlighted. Nothing from this table is used as data until you approve
        it.
      </div>
      <div className="review-grid">
        <div className="image-frame">{image.data && <img src={image.data.url} alt="The uploaded image" />}</div>
        <div className="review-side">
          <p>{extraction.data.description}</p>
          <Tags tags={extraction.data.tags} />
          <p className="muted small">Read by {extraction.data.model}</p>
        </div>
      </div>
      <ReviewTable id={id} extraction={extraction.data} />
    </section>
  );
}

function ReviewTable({ id, extraction }: { id: number; extraction: Extraction }) {
  const queryClient = useQueryClient();
  const [columns, setColumns] = useState(extraction.columns);
  const [rows, setRows] = useState(extraction.rows);
  const [dirty, setDirty] = useState(false);
  const uncertain = new Set(extraction.low_confidence_cells.map((c) => `${c.row}:${c.column}`));

  const refresh = (data: Extraction) => {
    queryClient.setQueryData(["extraction", id], data);
    void queryClient.invalidateQueries({ queryKey: ["upload", id] });
    setDirty(false);
  };
  const save = useMutation({ mutationFn: () => api.saveExtraction(id, { columns, rows }), onSuccess: refresh });
  const approve = useMutation({
    // save pending edits first, so what's approved is exactly what's on screen
    mutationFn: async () => {
      if (dirty) await api.saveExtraction(id, { columns, rows });
      return api.approveExtraction(id);
    },
    onSuccess: refresh,
  });

  const editCell = (r: number, c: number, value: string) => {
    setRows(rows.map((row, i) => (i === r ? row.map((cell, j) => (j === c ? value : cell)) : row)));
    setDirty(true);
  };
  const editColumn = (c: number, value: string) => {
    setColumns(columns.map((name, j) => (j === c ? value : name)));
    setDirty(true);
  };
  const addRow = () => {
    setRows([...rows, columns.map(() => "")]);
    setDirty(true);
  };
  const removeRow = (r: number) => {
    setRows(rows.filter((_, i) => i !== r));
    setDirty(true);
  };
  const busy = save.isPending || approve.isPending;
  const error = save.error ?? approve.error;

  return (
    <>
      <div className="table-scroll">
        <table className="table table-data review-table">
          <thead>
            <tr>
              <th className="num">#</th>
              {columns.map((name, c) => (
                <th key={c}>
                  <input aria-label={`Column ${c + 1} name`} value={name} onChange={(e) => editColumn(c, e.target.value)} />
                </th>
              ))}
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((row, r) => (
              <tr key={r}>
                <td className="num muted">{r + 1}</td>
                {row.map((cell, c) => {
                  const flagged = uncertain.has(`${r}:${c}`);
                  return (
                    <td key={c} className={flagged ? "uncertain" : undefined}>
                      <input
                        aria-label={`Row ${r + 1}, ${columns[c]}${flagged ? " (AI was unsure)" : ""}`}
                        title={flagged ? "AI wasn't sure about this value" : undefined}
                        value={cell}
                        onChange={(e) => editCell(r, c, e.target.value)}
                      />
                    </td>
                  );
                })}
                <td>
                  <button className="button button-quiet" onClick={() => removeRow(r)} aria-label={`Remove row ${r + 1}`}>
                    Remove
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="pager">
        <span className="muted">
          {rows.length} rows · {uncertain.size} uncertain {uncertain.size === 1 ? "cell" : "cells"}
        </span>
        {error && <span className="error-text">{error.message}</span>}
        <button className="button button-quiet" onClick={addRow} disabled={busy}>
          Add row
        </button>
        <button className="button button-quiet" onClick={() => save.mutate()} disabled={busy || !dirty}>
          Save
        </button>
        <button className="button" onClick={() => approve.mutate()} disabled={busy}>
          Approve
        </button>
      </div>
    </>
  );
}

/** The AI's description of an image that's already ready (no review needed). */
export function ExtractionSummary({ id }: { id: number }) {
  // 404 just means AI extraction didn't run for this image: show nothing
  const extraction = useQuery({ queryKey: ["extraction", id], queryFn: () => api.getExtraction(id), retry: false });
  if (!extraction.data) return null;
  return (
    <section className="panel review-side">
      <p>{extraction.data.description}</p>
      <Tags tags={extraction.data.tags} />
      <p className="muted small">
        Described by AI ({extraction.data.model})
        {extraction.data.reviewed_at && " · table checked by a person"}
      </p>
    </section>
  );
}

function Tags({ tags }: { tags: string[] }) {
  if (tags.length === 0) return null;
  return (
    <ul className="tags">
      {tags.map((t) => (
        <li key={t} className="tag">
          {t}
        </li>
      ))}
    </ul>
  );
}
