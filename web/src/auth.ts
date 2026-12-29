import { User, WebStorageStateStore } from "oidc-client-ts";
import type { AuthProviderProps } from "react-oidc-context";

/**
 * Sign-in goes through an OIDC identity provider (Keycloak locally). The browser is
 * sent there, the person signs in (Google, GitHub, or email), and comes back with a
 * short-lived access token that we send to the API on every request.
 * Any standard OIDC provider works: only these settings would change.
 */
const authority = import.meta.env.VITE_OIDC_AUTHORITY ?? "http://localhost:8080/realms/durango";
const clientId = import.meta.env.VITE_OIDC_CLIENT_ID ?? "durango-web";

export const oidcConfig: AuthProviderProps = {
  authority,
  client_id: clientId,
  redirect_uri: `${window.location.origin}/auth/callback`,
  post_logout_redirect_uri: window.location.origin,
  scope: "openid profile email",
  // sessionStorage: survives a page reload, gone when the tab closes
  userStore: new WebStorageStateStore({ store: window.sessionStorage }),
};

/** For code outside React (the API client): the current access token, if signed in. */
export function getAccessToken(): string | undefined {
  const stored = sessionStorage.getItem(`oidc.user:${authority}:${clientId}`);
  if (!stored) return undefined;
  const user = User.fromStorageString(stored);
  return user.expired ? undefined : user.access_token;
}

/** Keycloak identity-provider aliases shown as "Continue with ..." buttons. */
export const socialProviders: string[] = (import.meta.env.VITE_AUTH_PROVIDERS ?? "google,github")
  .split(",")
  .map((p: string) => p.trim())
  .filter(Boolean);

const LABELS: Record<string, string> = { google: "Google", github: "GitHub", microsoft: "Microsoft" };
export const providerLabel = (alias: string) => LABELS[alias] ?? alias;

/** Where to go after sign-in: the page the person was trying to open. */
export function returnTo(state: unknown): string {
  if (typeof state === "object" && state !== null && "returnTo" in state) {
    const path = (state as { returnTo: unknown }).returnTo;
    if (typeof path === "string" && path.startsWith("/") && !path.startsWith("//")) return path;
  }
  return "/";
}
