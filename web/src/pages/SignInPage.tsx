import { useAuth } from "react-oidc-context";
import { useLocation } from "react-router";
import { Mail } from "lucide-react";

import { providerLabel, socialProviders } from "../auth";

export function SignInPage({ error }: { error?: string }) {
  const auth = useAuth();
  const location = useLocation();
  const state = { returnTo: location.pathname + location.search };

  // kc_idp_hint makes Keycloak skip its own page and go straight to Google/GitHub
  const signIn = (provider?: string) =>
    void auth.signinRedirect({
      state,
      extraQueryParams: provider ? { kc_idp_hint: provider } : undefined,
    });

  return (
    <div className="signin">
      <div className="signin-brand">
        <img src="/logo-mark.svg" alt="" className="signin-logo" />
        <span>Durango</span>
      </div>
      <div className="signin-card">
        <h1>Log in</h1>

        <div className="signin-buttons">
        {socialProviders.map((p) => (
            <button key={p} className="button button-outline" onClick={() => signIn(p)}>
              <img src={`/providers/${p}.svg`} alt="" width={18} height={18} />
              Continue with {providerLabel(p)}
            </button>
        ))}
          <div className="divider">or</div>
          <button className="button" onClick={() => signIn()}>
            <Mail size={18} />
            Continue with email
          </button>
        </div>

        {error && <p className="error-text">{error}</p>}
      </div>
    </div>
  );
}
