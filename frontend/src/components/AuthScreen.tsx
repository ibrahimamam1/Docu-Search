import { useState, type FormEvent } from "react";
import { FileSearch, Sparkles } from "lucide-react";
import { ApiError, authApi } from "../api/client";
import { useAuthStore } from "../stores/authStore";

export function AuthScreen() {
  const setSession = useAuthStore((s) => s.setSession);
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const resp =
        mode === "login"
          ? await authApi.login(email, password)
          : await authApi.register(email, password, fullName);
      setSession(resp.access_token, resp.user);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Authentication failed");
    } finally {
      setLoading(false);
    }
  };

  const handleDemo = async () => {
    setError(null);
    setLoading(true);
    try {
      const resp = await authApi.demoLogin();
      setSession(resp.access_token, resp.user);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Demo login failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      style={{
        minHeight: "100%",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: "1.5rem",
      }}
    >
      <div
        style={{
          width: "100%",
          maxWidth: 420,
          background: "var(--bg-secondary)",
          border: "1px solid var(--border-subtle)",
          borderRadius: 12,
          padding: "2rem",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8 }}>
          <FileSearch size={24} color="#3b82f6" />
          <h1 style={{ fontSize: "1.25rem", margin: 0 }}>DocuSearch Workspace</h1>
        </div>
        <p style={{ color: "var(--text-secondary)", fontSize: "0.9rem", marginTop: 0 }}>
          Multi-tenant hybrid search &amp; cited document intelligence.
        </p>

        <button
          type="button"
          onClick={handleDemo}
          disabled={loading}
          style={{
            width: "100%",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            gap: 8,
            padding: "0.7rem 1rem",
            borderRadius: 8,
            border: "1px solid #3b82f6",
            background: "rgba(59, 130, 246, 0.14)",
            color: "#93c5fd",
            fontWeight: 600,
            marginBottom: "1.25rem",
          }}
        >
          <Sparkles size={16} />
          Try Demo Workspace
        </button>

        <div style={{ display: "flex", gap: 8, marginBottom: "1rem" }}>
          {(["login", "register"] as const).map((tab) => (
            <button
              key={tab}
              type="button"
              onClick={() => {
                setMode(tab);
                setError(null);
              }}
              style={{
                flex: 1,
                padding: "0.5rem",
                borderRadius: 6,
                border: "1px solid var(--border-subtle)",
                background: mode === tab ? "var(--bg-tertiary)" : "transparent",
                color: mode === tab ? "var(--text-primary)" : "var(--text-secondary)",
                fontWeight: 500,
              }}
            >
              {tab === "login" ? "Sign In" : "Create Account"}
            </button>
          ))}
        </div>

        <form onSubmit={handleSubmit} style={{ display: "grid", gap: "0.75rem" }}>
          {mode === "register" && (
            <input
              required
              placeholder="Full Name"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              style={inputStyle}
            />
          )}
          <input
            required
            type="email"
            placeholder="Email address"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            style={inputStyle}
          />
          <input
            required
            type="password"
            minLength={8}
            placeholder="Password (min 8 chars)"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            style={inputStyle}
          />
          {error && (
            <div style={{ color: "#fca5a5", fontSize: "0.85rem" }}>{error}</div>
          )}
          <button
            type="submit"
            disabled={loading}
            style={{
              padding: "0.7rem 1rem",
              borderRadius: 8,
              border: "none",
              background: "var(--accent)",
              color: "white",
              fontWeight: 600,
            }}
          >
            {loading ? "Working..." : mode === "login" ? "Sign In" : "Create Account"}
          </button>
        </form>
      </div>
    </div>
  );
}

const inputStyle = {
  padding: "0.65rem 0.75rem",
  borderRadius: 8,
  border: "1px solid var(--border-subtle)",
  background: "var(--bg-primary)",
  color: "var(--text-primary)",
  fontSize: "0.92rem",
} as const;
