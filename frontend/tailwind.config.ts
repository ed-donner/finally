import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: {
          950: "#080b10",
          900: "#0d1117",
          850: "#11161e",
          800: "#161b22",
          700: "#1f2630",
          600: "#2a323d",
          500: "#3a4350",
        },
        mute: { DEFAULT: "#7d8590", dim: "#565e69", bright: "#c9d1d9" },
        accent: { yellow: "#ecad0a", blue: "#209dd7", purple: "#753991" },
        up: "#22c55e",
        down: "#ef4444",
      },
      fontFamily: {
        mono: ['"JetBrains Mono"', "ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
        sans: ['"IBM Plex Sans"', "ui-sans-serif", "system-ui", "sans-serif"],
      },
    },
  },
  plugins: [],
};

export default config;
