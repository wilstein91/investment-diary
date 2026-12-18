import type { Metadata } from "next";
import { Suspense } from "react";
import { Noto_Sans_KR, Noto_Serif_KR } from "next/font/google";
import Nav from "@/components/Nav";
import "./globals.css";

const sans = Noto_Sans_KR({ variable: "--font-sans-kr", preload: false, display: "swap" });
const serif = Noto_Serif_KR({ variable: "--font-serif-kr", preload: false, display: "swap", weight: ["400", "600", "700"] });

export const metadata: Metadata = {
  title: "투자일기",
  description: "그날 AI와 나눈 투자 공부를 일기 한 장으로",
};

// TODO: 로그인(보류) — 지금은 한 사람(현준님)만 쓰므로 로그인 없이 바로 화면을 보여 줍니다.
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ko" className={`${sans.variable} ${serif.variable} h-full antialiased`}>
      <body className="min-h-full flex flex-col">
        <Suspense fallback={<div className="h-14" />}>
          <Nav />
        </Suspense>
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6">{children}</main>
      </body>
    </html>
  );
}
