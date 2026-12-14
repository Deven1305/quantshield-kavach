// A tiny hash router: the console is one page app, so links are "#/app/overview" and need no server routes.
import { useEffect, useState } from "react";

export function currentPath(): string {
  const hash = window.location.hash.replace(/^#/, "");
  return hash || "/";
}

export function useRoute(): string {
  const [path, setPath] = useState(currentPath());
  useEffect(() => {
    const onChange = () => setPath(currentPath());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return path;
}

export function go(path: string): void {
  if (currentPath() !== path) window.location.hash = path;
  window.scrollTo({ top: 0 });
}
