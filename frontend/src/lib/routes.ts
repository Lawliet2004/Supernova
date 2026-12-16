/** "/" serves the landing page; "/app" and below serve the workspace. */
export function isAppPath(pathname: string): boolean {
  return pathname === "/app" || pathname.startsWith("/app/");
}
