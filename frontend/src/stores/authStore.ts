import { create } from "zustand";
import type { User } from "../types/api";

interface AuthState {
  accessToken: string | null;
  user: User | null;
  bootstrapping: boolean;
  setSession: (accessToken: string, user: User) => void;
  clearSession: () => void;
  setBootstrapping: (val: boolean) => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  accessToken: null,
  user: null,
  bootstrapping: true,
  setSession: (accessToken, user) =>
    set({ accessToken, user, bootstrapping: false }),
  clearSession: () =>
    set({ accessToken: null, user: null, bootstrapping: false }),
  setBootstrapping: (bootstrapping) => set({ bootstrapping }),
}));
