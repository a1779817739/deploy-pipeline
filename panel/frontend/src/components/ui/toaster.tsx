import { useEffect, useState, type CSSProperties } from "react";
import { Toaster as SonnerToaster, type ToasterProps } from "sonner";

import { cn } from "./utils";

function useDarkClass() {
  const [isDark, setIsDark] = useState(() =>
    typeof document !== "undefined"
      ? document.documentElement.classList.contains("dark")
      : false,
  );

  useEffect(() => {
    const root = document.documentElement;
    const updateTheme = () => setIsDark(root.classList.contains("dark"));

    updateTheme();
    const observer = new MutationObserver(updateTheme);
    observer.observe(root, {
      attributes: true,
      attributeFilter: ["class"],
    });

    return () => observer.disconnect();
  }, []);

  return isDark;
}

export function Toaster({ className, style, toastOptions, ...props }: ToasterProps) {
  const isDark = useDarkClass();

  const themeStyle = {
    "--normal-bg": "var(--popover)",
    "--normal-text": "var(--popover-foreground)",
    "--normal-border": "var(--border)",
    "--border-radius": "10px",
    fontFamily: "var(--font-sans)",
  } as CSSProperties;

  return (
    <SonnerToaster
      {...props}
      theme={isDark ? "dark" : "light"}
      closeButton
      richColors
      className={cn("toaster group", className)}
      toastOptions={{
        ...toastOptions,
        classNames: {
          ...toastOptions?.classNames,
          toast: cn(
            "group toast group-[.toaster]:border-border group-[.toaster]:bg-popover group-[.toaster]:text-popover-foreground group-[.toaster]:shadow-popover",
            toastOptions?.classNames?.toast,
          ),
          description: cn(
            "group-[.toaster]:text-muted-foreground",
            toastOptions?.classNames?.description,
          ),
          actionButton: cn(
            "group-[.toaster]:bg-primary group-[.toaster]:text-primary-foreground",
            toastOptions?.classNames?.actionButton,
          ),
          cancelButton: cn(
            "group-[.toaster]:bg-secondary group-[.toaster]:text-secondary-foreground",
            toastOptions?.classNames?.cancelButton,
          ),
        },
      }}
      style={{ ...themeStyle, ...style }}
    />
  );
}
