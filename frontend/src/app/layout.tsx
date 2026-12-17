import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "News-Based Trading Competition",
  description: "Physically operated news-based trading competition",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
