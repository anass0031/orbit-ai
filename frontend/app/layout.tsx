import "./globals.css";
import React from "react";
import { THEME_SCRIPT } from "@/lib/theme";
import { Providers } from "./providers";

export const metadata = {
  title: "ORBIT AI — Data & AI Platform",
  description: "Import files, discover their schema and store them in the Bronze layer of the lakehouse.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className="dark" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body className="bg-orbit-bg text-orbit-text antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
