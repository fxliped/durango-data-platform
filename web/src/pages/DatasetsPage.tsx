import { DatasetTable } from "../components/DatasetTable";
import { Dropzone } from "../components/Dropzone";

/** Everything you've uploaded, newest first. */
export function DatasetsPage() {
  return (
    <>
      <header className="page-header">
        <h1>Datasets</h1>
        <p className="muted">Files you've uploaded. Open one to see its schema and rows.</p>
      </header>
      <Dropzone />
      <DatasetTable />
    </>
  );
}
