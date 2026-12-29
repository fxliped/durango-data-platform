import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Database, FolderKanban, Sparkles, Upload } from "lucide-react";
import { useAuth } from "react-oidc-context";
import { Link } from "react-router";

import { api, type User } from "../api/client";
import { DatasetTable } from "../components/DatasetTable";

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

/** Landing page after sign-in: where to go next, and what you touched last. */
export function HomePage({ user }: { user: User }) {
  const auth = useAuth();
  const firstName = auth.user?.profile.given_name ?? user.username;
  const uploads = useQuery({ queryKey: ["uploads", { workspaceId: undefined }], queryFn: () => api.listUploads() });
  const workspaces = useQuery({ queryKey: ["workspaces"], queryFn: api.listWorkspaces });

  const links = [
    { to: "/datasets", icon: Upload, title: "Upload data", text: "Add a CSV, TSV, or image. We profile it for you." },
    {
      to: "/datasets",
      icon: Database,
      title: "Datasets",
      text: uploads.data ? `${uploads.data.length} uploaded` : "Browse what you've uploaded",
    },
    {
      to: "/workspaces",
      icon: FolderKanban,
      title: "Workspaces",
      text: workspaces.data ? `${workspaces.data.length} shared spaces` : "Group data for a response",
    },
    { to: "/insights", icon: Sparkles, title: "Insights", text: "Plain-language findings (coming soon)" },
  ];

  return (
    <>
      <header className="page-header">
        <h1>
          {greeting()}, {firstName}
        </h1>
        <p className="muted">Pick up where you left off.</p>
      </header>

      <div className="quick-links">
        {links.map(({ to, icon: Icon, title, text }) => (
          <Link key={title} to={to} className="quick-link">
            <Icon size={20} strokeWidth={1.75} />
            <div>
              <strong>{title}</strong>
              <span className="muted small">{text}</span>
            </div>
            <ArrowRight size={16} className="quick-link-arrow" />
          </Link>
        ))}
      </div>

      <section className="home-section">
        <div className="section-head">
          <h2>Recent datasets</h2>
          <Link to="/datasets">View all</Link>
        </div>
        <DatasetTable limit={5} />
      </section>
    </>
  );
}
