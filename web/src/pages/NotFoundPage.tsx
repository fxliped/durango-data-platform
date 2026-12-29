import { Link } from "react-router";

export function NotFoundPage() {
  return (
    <header className="page-header">
      <h1>Page not found</h1>
      <p className="muted">
        That page doesn't exist. <Link to="/datasets">Back to datasets</Link>
      </p>
    </header>
  );
}
