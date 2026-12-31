import "@fontsource-variable/manrope";
import "@fontsource-variable/space-grotesk";
import "./style.css";
export const metadata = {
  title: "Memora · Private knowledge assistant",
  description: "Your notes, memory and reminders in one private workspace.",
};
export default function Layout({ children }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
