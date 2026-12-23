import type { ReactNode } from "react";
import { cookies } from "next/headers";

import { COOKIE, whoIs } from "../lib/session";
import { signOut } from "./actions";
import "./globals.css";

export const metadata = { title: "TesseraCore control room" };
export const dynamic = "force-dynamic";

export default async function Layout({ children }: { children: ReactNode }) {
  const token = (await cookies()).get(COOKIE)?.value ?? "";
  // A layout error cannot be caught by the error page, so an unreachable ledger is left to the page to report.
  const me = await whoIs(token).catch(() => null);
  return (
    <html lang="en">
      <body>
        <header>
          <strong>TesseraCore</strong>
          <nav>
            <a href="/">Queue</a>
            <a href="/history">History</a>
            <a href="/flags">Flags</a>
          </nav>
          {me ? (
            <form action={signOut}>
              <span>Signed in as {me}</span> <button type="submit" className="quiet">Sign out</button>
            </form>
          ) : (
            <a href="/sign-in">Sign in</a>
          )}
        </header>
        <main>{children}</main>
      </body>
    </html>
  );
}
