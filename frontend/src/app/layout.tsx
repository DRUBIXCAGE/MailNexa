import type { Metadata } from "next";
import { Navbar } from "@/components/Navbar";
import { ToastViewport } from "@/components/ToastViewport";
import "./globals.css";

export const metadata: Metadata = {
  title: "MailNexa — Local Invoice Sender & Deliverability Tester",
  description: "Single-user invoice generation and SMTP deliverability testing dashboard.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <meta name="color-scheme" content="light dark" />
        <script
          dangerouslySetInnerHTML={{
            __html: `try{var s=localStorage.getItem("color-scheme");if(s==="light"||s==="dark"){document.querySelector('meta[name="color-scheme"]').content=s;}}catch(e){}`,
          }}
        />
      </head>
      <body className="min-h-screen antialiased">
        <Navbar />
        <main className="mx-auto max-w-6xl px-4 py-6 sm:px-6 sm:py-8">{children}</main>
        <ToastViewport />
      </body>
    </html>
  );
}
