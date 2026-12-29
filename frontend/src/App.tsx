import { Navigate, Outlet, Route, Routes, useMatch } from "react-router-dom";
import { GuestRoute, ProtectedRoute } from "./components/ProtectedRoute";
import { AuthProvider } from "./lib/auth";
import ChatPage from "./pages/ChatPage";
import ForgotPasswordPage from "./pages/ForgotPasswordPage";
import LoginPage from "./pages/LoginPage";
import RegisterPage from "./pages/RegisterPage";
import FinancePage from "./pages/FinancePage";
import SettingsPage from "./pages/SettingsPage";

// Keep in-flight chat turns alive while the signed-in user visits Settings.
function Workspace() {
  const visible = !!useMatch("/chat");
  return (
    <>
      <div hidden={!visible}><ChatPage visible={visible} /></div>
      <Outlet />
    </>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <Routes>
        <Route path="/" element={<Navigate to="/chat" replace />} />

        <Route element={<GuestRoute />}>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/register" element={<RegisterPage />} />
          <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        </Route>

        <Route element={<ProtectedRoute />}>
          <Route element={<Workspace />}>
            <Route path="/chat" element={null} />
            {["dashboard","transactions","plans","receipts"].map(path => <Route key={path} path={"/"+path} element={<FinancePage key={path} view={path}/>}/>)}
            <Route path="/portfolio" element={<SettingsPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Route>
        </Route>

        <Route path="*" element={<Navigate to="/chat" replace />} />
      </Routes>
    </AuthProvider>
  );
}
