import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

export function middleware(request: NextRequest) {
	// Auth is now handled client-side with backend JWT. Allow all routes.
	return NextResponse.next();
}

export const config = {
	matcher: ["/:path*"],
};
