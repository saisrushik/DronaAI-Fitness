import type { User } from "../context/AuthContext";

/** Where a signed-in user starts: the coach's roster or the customer's plan. */
export function homePath(user: User): string {
  return user.role === "coach" ? "/customers" : "/workout-plan";
}
