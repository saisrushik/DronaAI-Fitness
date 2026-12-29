import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api, SESSION_EXPIRED_EVENT } from "../lib/api";
import type { Injury } from "../lib/profileOptions";

export type UnitSystem = "metric" | "imperial";

export type Role = "customer" | "coach";

export interface CustomerProfile {
  id: string;
  coach_id: string | null;
  share_code: string;
  date_of_birth: string | null;
  age: number | null;
  gender: string | null;
  country: string;
  height_cm: number | null;
  weight_kg: number | null;
  waist_cm: number | null;
  neck_cm: number | null;
  hip_cm: number | null;
  activity_level: string | null;
  primary_goal: string | null;
  diet_type: string | null;
  budget_level: string | null;
  dietary_preferences: string[] | null;
  medical_conditions: string[] | null;
  stress_level: string | null;
  injuries: Injury[] | null;
  training_experience: string | null;
  training_location: string | null;
  training_days_per_week: number | null;
  profile_completed: boolean;
}

export interface CoachProfile {
  id: string;
  specialization: string | null;
  years_experience: number | null;
  bio: string | null;
  gender: string | null;
  date_of_birth: string | null;
  profile_completed: boolean;
  /** Where the voice assistant phones the coach, in international form: "+919876543210". */
  phone_number: string | null;
  /** When the coach agreed to be phoned. null means they have not agreed. */
  calls_agreed_at: string | null;
}

/** What the coach's profile form sends. */
export interface CoachProfileUpdate {
  specialization: string;
  years_experience: number;
  bio: string;
  /** null removes the number, which also ends the agreement to be phoned. */
  phone_number: string | null;
  /** The coach agrees to be phoned. Needs a number. */
  call_me: boolean;
}

/** One safety rule that blocked, changed or warned about advice (BRD FR-7.7). */
export interface SafetyEvent {
  rule: string;
  action: "blocked" | "adjusted" | "warned";
  detail: string;
}

export interface HealthMetrics {
  /** Limits applied to the calorie target. */
  safety: SafetyEvent[];
  inputs: {
    weight_kg: number;
    height_cm: number;
    age: number;
    gender: string;
    activity_level: string;
    activity_multiplier: number;
    goal: string;
    protein_per_kg: number;
    fat_share: number;
    waist_cm: number | null;
    neck_cm: number | null;
    hip_cm: number | null;
  };
  calorie_breakdown: {
    tdee: number;
    goal_delta: number;
    coach_adjustment: number;
    floor: number;
    target: number;
    expected_weekly_change_kg: number;
  };
  bmi: { value: number; who: string; asian: string; primary: "who" | "asian" };
  bmr: number;
  tdee: number;
  target_calories: number;
  calorie_floor_applied: boolean;
  macros: { protein_g: number; carbs_g: number; fat_g: number };
  body_fat: { value: number; category: string } | null;
  lean_body_mass: number;
  ideal_weight: number;
  healthy_weight: { who: [number, number]; asian: [number, number] };
  heart_rate: { max: number; zones: { name: string; low: number; high: number }[] };
}

export interface User {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  full_name: string;
  role: Role;
  unit_system: UnitSystem;
  profile_completed: boolean;
  customer: CustomerProfile | null;
  coach: CoachProfile | null;
  metrics: HealthMetrics | null;
}

interface Credentials {
  email: string;
  password: string;
  /** "Keep me signed in". Off: the sign-in ends when the browser is closed. */
  remember_me: boolean;
}

export interface RegisterInput {
  first_name: string;
  last_name: string;
  email: string;
  password: string;
  role: Role;
  accepted_disclaimer: boolean;
  date_of_birth?: string;
  gender?: string;
  country?: string;
}

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  login: (input: Credentials) => Promise<User>;
  register: (input: RegisterInput) => Promise<User>;
  logout: () => Promise<void>;
  logoutEverywhere: () => Promise<void>;
  deleteAccount: (password: string) => Promise<void>;
  setUser: (user: User) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

// The session cookies are httpOnly, so scripts can't see whether anyone is signed in. This only
// remembers a known sign-out, to avoid asking the API (and logging 401s) on every page load.
const SIGNED_OUT_KEY = "auth:signed-out";

function rememberSignedOut(signedOut: boolean) {
  try {
    if (signedOut) localStorage.setItem(SIGNED_OUT_KEY, "1");
    else localStorage.removeItem(SIGNED_OUT_KEY);
  } catch {
    // Storage can be blocked; the app then just asks the API each time.
  }
}

function knownSignedOut(): boolean {
  try {
    return localStorage.getItem(SIGNED_OUT_KEY) === "1";
  } catch {
    return false;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  // The session cookie is sent automatically, so just ask the API who we are.
  useEffect(() => {
    if (knownSignedOut()) {
      setLoading(false);
      return;
    }
    api
      .get<User>("/auth/me")
      .then(setUser)
      .catch(() => setUser(null))
      .finally(() => setLoading(false));
  }, []);

  // Signed out elsewhere, revoked, or idle past the refresh window.
  useEffect(() => {
    const onExpired = () => {
      rememberSignedOut(true);
      setUser(null);
    };
    window.addEventListener(SESSION_EXPIRED_EVENT, onExpired);
    return () => window.removeEventListener(SESSION_EXPIRED_EVENT, onExpired);
  }, []);

  useEffect(() => {
    if (user) rememberSignedOut(false);
  }, [user]);

  const signedOut = () => {
    rememberSignedOut(true);
    setUser(null);
  };

  const value: AuthContextValue = {
    user,
    loading,
    login: async (input) => {
      const me = await api.post<User>("/auth/login", input);
      setUser(me);
      return me;
    },
    register: async (input) => {
      const me = await api.post<User>("/auth/register", input);
      setUser(me);
      return me;
    },
    logout: async () => {
      const ended = await api.post("/auth/logout").then(
        () => true,
        () => false,
      );
      // If the request failed the session is still live, so the next load must check it.
      if (ended) signedOut();
      else setUser(null);
    },
    logoutEverywhere: async () => {
      await api.post("/auth/logout-all");
      signedOut();
    },
    deleteAccount: async (password) => {
      await api.post("/auth/me/delete", { password });
      signedOut();
    },
    setUser,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider");
  return context;
}
