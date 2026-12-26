import { Navigate, Outlet } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { homePath } from "../lib/home";

/**
 * For the login and sign-up pages: someone who is already signed in is sent to their own
 * pages instead of being shown a form. To use another account they log out first.
 *
 * The form is shown while the sign-in check is still running, so a visitor never waits for it.
 */
export default function GuestOnly() {
  const { user } = useAuth();
  return user ? <Navigate to={homePath(user)} replace /> : <Outlet />;
}
