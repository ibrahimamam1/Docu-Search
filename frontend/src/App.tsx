import { useEffect } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { refreshAccessToken } from "./api/client";
import { AuthScreen } from "./components/AuthScreen";
import { WorkspaceShell } from "./components/WorkspaceShell";
import { useAuthStore } from "./stores/authStore";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

function AppContent() {
  const accessToken = useAuthStore((s) => s.accessToken);
  const bootstrapping = useAuthStore((s) => s.bootstrapping);

  useEffect(() => {
    void refreshAccessToken();
  }, []);

  if (bootstrapping) {
    return (
      <div
        style={{
          height: "100%",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          color: "var(--text-secondary)",
        }}
      >
        Restoring session...
      </div>
    );
  }

  return accessToken ? <WorkspaceShell /> : <AuthScreen />;
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <AppContent />
    </QueryClientProvider>
  );
}

export default App;
