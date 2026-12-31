import { useEffect, useRef } from "react";
export function Brand() {
  return (
    <div className="brand">
      <svg width="40" height="35" viewBox="0 0 44 36" fill="none">
        <path
          d="M4 26L13 9C16 3 22 6 20 12L15 24C13 30 19 32 22 26L31 9C34 3 40 6 38 12L32 27"
          stroke="currentColor"
          strokeWidth="6"
          strokeLinecap="round"
        />
      </svg>
      Memora
    </div>
  );
}
export function Art() {
  const ref = useRef();
  useEffect(() => {
    const c = ref.current.getContext("2d"),
      { sin, cos, PI } = Math;
    c.clearRect(0, 0, 1600, 1300);
    let seed = 95;
    function random() {
      seed = (seed * 16807) % 2147483647;
      return seed / 2147483647;
    }
    for (let i = 0; i < 2200; i++) {
      c.fillStyle = "rgba(200,255,160," + random() ** 4 * 0.55 + ")";
      c.beginPath();
      c.arc(random() * 1600, random() * 1300, random() * 2, 0, 2 * PI);
      c.fill();
    }
    c.globalCompositeOperation = "lighter";
    for (let i = 0; i < 145; i++) {
      const t = (2 * PI * i) / 145;
      for (let j = 0; j < 680; j++) {
        const a = (j / 680) * 2 * PI,
          r = 430 + 137 * cos(t + 3 * a) + 65 * sin(3 * a + 0.6);
        const x = r * cos(a),
          y =
            r * sin(a) * 0.71 +
            180 * sin(t + 3 * a) * 0.53 +
            126 * sin(2 * a + 0.4);
        const X = 800 + x * 0.91 + y * 0.41,
          Y = 650 - x * 0.41 + y * 0.91;
        const light = (0.5 + 0.5 * sin(t + 3 * a)) * 0.65 + 0.35;
        c.fillStyle = "rgba(150,255,48," + (0.2 + 0.66 * light ** 2) + ")";
        c.beginPath();
        c.arc(X, Y, 0.6 + 1.45 * light, 0, PI * 2);
        c.fill();
        if (random() < 0.05) {
          c.fillStyle = "rgba(204,255,175,.55)";
          c.fillRect(
            X + (random() - 0.5) * 145,
            Y + (random() - 0.5) * 145,
            2,
            2,
          );
        }
      }
    }
  }, []);
  return (
    <canvas aria-hidden ref={ref} width="1600" height="1300" className="art" />
  );
}
