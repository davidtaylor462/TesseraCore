/**
 * The app answers only under its own local names, and only accepts changes sent by its own pages.
 * This stops another website, or a host name rebound to 127.0.0.1, from using a signed-in browser.
 */
export function allowed(method: string, host: string | null, origin: string | null): boolean {
  const port = process.env.TESSERA_WEB_PORT ?? "3000";
  if (host !== `127.0.0.1:${port}` && host !== `localhost:${port}`) return false;
  return method === "GET" || method === "HEAD" || origin === `http://${host}`;
}
