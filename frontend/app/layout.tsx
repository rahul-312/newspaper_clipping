import "./style.css";
export const metadata = { title: "Folio | Newspaper desk" };
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
