import { Navigate, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../lib/auth";

function SessionCheck() {
  return (
    <div className="route-loading" role="status" aria-live="polite">
      Checking your session…
    </div>
  );
}

export function ProtectedRoute() {
  const { token, status } = useAuth();
  const location = useLocation();
  if (status === "loading") return <SessionCheck />;
  if (!token || status === "anonymous") {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }
  return <Outlet />;
}

export function GuestRoute() {
  const { token, status } = useAuth();
  if (status === "loading") return <SessionCheck />;
  if (token && status === "authenticated") return <Navigate to="/chat" replace />;
  return <Outlet />;
}
