"use client";

import React from "react";

export function useBackendToken() {
    const [token, setToken] = React.useState<string | null>(null);

    React.useEffect(() => {
        try {
            const stored = localStorage.getItem("backend_jwt");
            if (stored) setToken(stored);
        } catch {}
    }, []);

    const saveToken = React.useCallback((newToken: string) => {
        try {
            localStorage.setItem("backend_jwt", newToken);
            setToken(newToken);
        } catch {}
    }, []);

    const clearToken = React.useCallback(() => {
        try {
            localStorage.removeItem("backend_jwt");
        } catch {}
        setToken(null);
    }, []);

    return { token, saveToken, clearToken };
}


