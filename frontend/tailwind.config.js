/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        // 12 个 agent 的固定色板
        agent: {
          'coordinator': '#f59e0b',
          'architect': '#8b5cf6',
          'product-owner': '#ec4899',
          'backend-impl': '#3b82f6',
          'frontend-impl': '#10b981',
          'data-impl': '#0ea5e9',
          'devops-impl': '#f97316',
          'code-reviewer': '#06b6d4',
          'security-reviewer': '#dc2626',
          'test-reviewer': '#7c3aed',
          'docs-reviewer': '#a855f7',
          'user': '#94a3b8',
        },
      },
      fontFamily: {
        sans: ['Inter', '-apple-system', 'BlinkMacSystemFont', 'sans-serif'],
        mono: ['JetBrains Mono', 'Menlo', 'monospace'],
      },
    },
  },
  plugins: [],
};