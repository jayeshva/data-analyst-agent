import { useEffect, useState, type ReactNode } from "react";
import { Loader2, LockKeyhole } from "lucide-react";
import { SIGNED_OUT, api, session } from "../api";
import { Brand } from "./Shell";

type State = "checking" | "open" | "signed-in" | "signed-out";

/** Shows the app, or a password screen when the server has ANALYST_PASSWORD set. */
export function SignInGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>("checking");

  useEffect(() => {
    api
      .auth()
      .then((a) => {
        session.required = a.required;
        setState(!a.required ? "open" : a.ok ? "signed-in" : "signed-out");
      })
      .catch(() => setState("open")); // backend unreachable: the app shows its own error
    const out = () => setState("signed-out");
    window.addEventListener(SIGNED_OUT, out);
    return () => window.removeEventListener(SIGNED_OUT, out);
  }, []);

  if (state === "checking")
    return (
      <div className="flex h-dvh items-center justify-center bg-paper text-ink-faint">
        <Loader2 className="h-5 w-5 animate-spin" />
      </div>
    );
  if (state === "signed-out") return <SignIn onDone={() => setState("signed-in")} />;
  return <>{children}</>;
}

function SignIn({ onDone }: { onDone: () => void }) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password || busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.login(password);
      onDone();
    } catch (err) {
      setError((err as Error).message);
      setPassword("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex h-dvh items-center justify-center bg-paper bg-[radial-gradient(900px_500px_at_70%_-10%,var(--color-glow)_0%,transparent_60%)] px-6">
      <form onSubmit={submit} className="animate-rise w-full max-w-sm space-y-6 rounded-2xl border border-line bg-surface p-8 shadow-lift">
        <Brand />
        <div className="space-y-1">
          <h1 className="font-display text-2xl font-medium text-ink">Sign in</h1>
          <p className="text-sm text-ink-soft">This analyst is private. Enter the password to continue.</p>
        </div>
        <label className="block space-y-1.5">
          <span className="text-xs font-medium text-ink-soft">Password</span>
          <div className="flex items-center gap-2 rounded-xl border border-line bg-paper px-3 focus-within:border-moss-500">
            <LockKeyhole className="h-4 w-4 text-ink-faint" />
            <input
              type="password"
              autoFocus
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full bg-transparent py-2.5 text-sm text-ink outline-none placeholder:text-ink-faint"
              placeholder="••••••••"
            />
          </div>
        </label>
        {error && <p className="rounded-lg bg-clay-50 px-3 py-2 text-sm text-clay-700">{error}</p>}
        <button
          type="submit"
          disabled={!password || busy}
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-moss-600 px-3 py-2.5 text-sm font-medium text-surface shadow-soft transition hover:bg-moss-700 disabled:opacity-50"
        >
          {busy && <Loader2 className="h-4 w-4 animate-spin" />} Sign in
        </button>
      </form>
    </div>
  );
}
