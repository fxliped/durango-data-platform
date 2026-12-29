import { useQueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { AuthProvider as OidcProvider } from "react-oidc-context";
import { useNavigate } from "react-router";

import { oidcConfig, returnTo } from "../auth";

/** react-oidc-context's provider, wired to the router and the query cache. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  return (
    <OidcProvider
      {...oidcConfig}
      // back from the identity provider: drop ?code=... from the URL, resume where we were
      onSigninCallback={(user) => navigate(returnTo(user?.state), { replace: true })}
      // signed out: forget every cached response from the previous user
      onRemoveUser={() => queryClient.clear()}
    >
      {children}
    </OidcProvider>
  );
}
