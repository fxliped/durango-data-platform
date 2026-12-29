import { useAuth } from "react-oidc-context";

/** Signed in with the identity provider, but the API refused the account
 *  (e.g. the email belongs to another account). Don't show the app; explain. */
export function AccountProblemPage({ message, onRetry }: { message: string; onRetry: () => void }) {
  const auth = useAuth();
  return (
    <div className="signin">
      <div className="signin-card">
        <img src="/logo.png" alt="" width={56} height={56} />
        <h1>We couldn't open your account</h1>
        <p className="error-text">{message}</p>
        <div className="signin-buttons">
          <button className="button" onClick={() => void auth.signoutRedirect()}>
            Sign out and try another way
          </button>
          <button className="button button-outline" onClick={onRetry}>
            Try again
          </button>
        </div>
      </div>
    </div>
  );
}
