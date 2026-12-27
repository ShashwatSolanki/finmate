import type { ReactNode } from "react";
import Brand from "./Brand";

export default function AuthLayout({children}: {children: ReactNode}) {
  return (
    <main className="auth-page">
      <aside className="auth-art">
        <Brand />
        <p>See the bigger<br/><em>financial picture.</em></p>
      </aside>
      <section className="auth-panel">
        <div className="auth-card">
          <Brand />
          {children}
        </div>
      </section>
    </main>
  );
}
