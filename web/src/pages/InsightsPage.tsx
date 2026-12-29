import { Sparkles } from "lucide-react";
import { Link } from "react-router";

export function InsightsPage() {
  return (
    <>
      <header className="page-header">
        <h1>Insights</h1>
        <p className="muted">Plain-language findings about your data.</p>
      </header>
      <div className="empty-state">
        <Sparkles size={28} strokeWidth={1.5} />
        <p>Insights are on the way</p>
        <p className="muted small">
          Soon you'll be able to ask questions about a dataset and get answers you can act on.
          Until then, explore your <Link to="/datasets">datasets</Link>.
        </p>
      </div>
    </>
  );
}
