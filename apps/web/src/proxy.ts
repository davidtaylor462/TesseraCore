import { NextResponse, type NextRequest } from "next/server";

import { allowed } from "./lib/guard";

export function proxy(request: NextRequest) {
  if (allowed(request.method, request.headers.get("host"), request.headers.get("origin"))) return NextResponse.next();
  return new NextResponse("Refused", { status: 403 });
}
