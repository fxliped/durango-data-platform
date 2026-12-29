import { useEffect } from "react";
import { useAuth } from "react-oidc-context";
import { Navigate, Route, Routes, useLocation } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { api, setUnauthorizedHandler } from "./api/client";
import { AccountProblemPage } from "./pages/AccountProblemPage";
import { HomePage } from "./pages/HomePage";

import { Layout } from "./components/Layout";
import { DatasetPage } from "./pages/DatasetPage";
import { DatasetsPage } from "./pages/DatasetsPage";
import { InsightsPage } from "./pages/InsightsPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { SignInPage } from "./pages/SignInPage";
import { WorkspacePage } from "./pages/WorkspacePage";
import { WorkspacesPage } from "./pages/WorkspacesPage";


export default function App() {
  const auth = useAuth();

  // Signed in with the identity provider is not enough: the API must accept us too.
  // Load our Durango account first and only show the app once that works.
  const me = useQuery({
    queryKey: ["me"],
    queryFn: api.me,
    enabled: auth.isAuthenticated,
    retry: false,
    staleTime: Infinity,
  });

  // the API said our token is no longer valid: drop it and show the sign-in page
  useEffect(() => {
    setUnauthorizedHandler(() => void auth.removeUser());
  }, [auth]);

  if (auth.isLoading || auth.activeNavigator) {
    return <div className="splash">Signing in…</div>;
  }
  if (!auth.isAuthenticated) return <SignInPage error={auth.error?.message} />;
  if (me.isPending) return <div className="splash">Loading your account…</div>;
  if (me.isError) return <AccountProblemPage message={me.error.message} onRetry={() => void me.refetch()} />;

  return (
    <Layout user={me.data}>
      <Routes>
        <Route path="/" element={<HomePage user={me.data} />} />
        <Route path="/auth/callback" element={<SignInCallback />} />
        <Route path="/datasets" element={<DatasetsPage />} />
        <Route path="/datasets/:id" element={<DatasetPage />} />
        <Route path="/workspaces" element={<WorkspacesPage />} />
        <Route path="/workspaces/:id" element={<WorkspacePage />} />
        <Route path="/insights" element={<InsightsPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </Layout>
  );
}

/** Where the identity provider sends the browser back to. AuthProvider's
 *  onSigninCallback navigates away once the sign-in is processed. */
function SignInCallback() {
  // read the router's location (not window.location) so this agrees with <Routes>
  const params = new URLSearchParams(useLocation().search);
  const arriving = params.has("state") && (params.has("code") || params.has("error"));
  return arriving ? <div className="splash">Signing in…</div> : <Navigate to="/" replace />;
}
