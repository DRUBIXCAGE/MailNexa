import { NextResponse, type NextRequest } from "next/server";

const SESSION_COOKIE = "mailnexa_session";

// Pages need a session cookie; the API itself checks that the session is real.
export function middleware(req: NextRequest) {
  if (req.cookies.get(SESSION_COOKIE)?.value) {
    return NextResponse.next();
  }
  const url = req.nextUrl.clone();
  const next = req.nextUrl.pathname + req.nextUrl.search;
  url.pathname = "/login";
  url.search = next && next !== "/" ? `?next=${encodeURIComponent(next)}` : "";
  return NextResponse.redirect(url);
}

export const config = {
  // Everything except the login page, API/unsubscribe proxies, Next assets and static files.
  matcher: ["/((?!login|api/|u/|_next/|favicon\\.ico|.*\\.(?:png|jpg|jpeg|svg|ico|webp|woff2?|ttf|css|js|map)$).*)"],
};
