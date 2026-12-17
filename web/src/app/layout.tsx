import type { Metadata, Viewport } from "next";
import { GeistSans } from "geist/font/sans";
import { AppShell } from "@/components/shell/AppShell";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "WarmthGrid", template: "%s | WarmthGrid" },
  description: "Predict the need. Position the resources. Protect the vulnerable. Winter-relief dispatch planning for Delhi.",
};

export const viewport: Viewport = { themeColor: "#0f1316", colorScheme: "dark" };

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en-IN" className={GeistSans.variable}>
      <body>
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
