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
        // 控制台深色表面层级
        ink: {
          950: '#060A12',
          900: '#0B0F1A',
          850: '#0E1424',
          800: '#121A2C',
          700: '#1B2740',
          600: '#283650',
          500: '#3A4A66',
        },
        // hairline 边框
        line: {
          DEFAULT: 'rgba(148, 163, 184, 0.13)',
          strong: 'rgba(148, 163, 184, 0.28)',
        },
      },
      fontFamily: {
        display: [
          '"Chakra Petch"', 'Inter', '"PingFang SC"', '"HarmonyOS Sans SC"',
          '"Microsoft YaHei"', '"Noto Sans SC"', 'system-ui', 'sans-serif',
        ],
        sans: [
          'Inter', '-apple-system', 'BlinkMacSystemFont', '"PingFang SC"',
          '"HarmonyOS Sans SC"', '"Microsoft YaHei"', '"Noto Sans SC"', 'sans-serif',
        ],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'Menlo', 'Consolas', 'monospace'],
      },
      keyframes: {
        'fade-up': {
          from: { opacity: '0', transform: 'translateY(10px)' },
          to: { opacity: '1', transform: 'translateY(0)' },
        },
        'fade-in': {
          from: { opacity: '0' },
          to: { opacity: '1' },
        },
        'scale-in': {
          from: { opacity: '0', transform: 'scale(.96) translateY(6px)' },
          to: { opacity: '1', transform: 'scale(1) translateY(0)' },
        },
        'slide-down': {
          from: { opacity: '0', transform: 'translateY(-8px)' },
          to: { opacity: '1', transform: 'translateY(0)' },
        },
        'toast-in': {
          from: { opacity: '0', transform: 'translateY(14px) scale(.97)' },
          to: { opacity: '1', transform: 'translateY(0) scale(1)' },
        },
        shimmer: {
          '100%': { backgroundPosition: '-200% 0' },
        },
        'pulse-soft': {
          '0%, 100%': { opacity: '1' },
          '50%': { opacity: '.35' },
        },
        'ping-dot': {
          '0%': { transform: 'scale(1)', opacity: '.55' },
          '80%, 100%': { transform: 'scale(2.4)', opacity: '0' },
        },
      },
      animation: {
        'fade-up': 'fade-up .45s cubic-bezier(.16,1,.3,1) both',
        'fade-in': 'fade-in .25s ease-out both',
        'scale-in': 'scale-in .28s cubic-bezier(.16,1,.3,1) both',
        'slide-down': 'slide-down .3s cubic-bezier(.16,1,.3,1) both',
        'toast-in': 'toast-in .32s cubic-bezier(.16,1,.3,1) both',
        shimmer: 'shimmer 1.6s linear infinite',
        'pulse-soft': 'pulse-soft 1.8s ease-in-out infinite',
        'ping-dot': 'ping-dot 1.8s cubic-bezier(0,0,.2,1) infinite',
      },
      boxShadow: {
        lift: '0 10px 30px -12px rgba(2, 6, 17, .7)',
        'glow-amber': '0 0 0 1px rgba(245, 158, 11, .22), 0 6px 28px -8px rgba(245, 158, 11, .22)',
        'inset-hairline': 'inset 0 1px 0 rgba(255, 255, 255, .04)',
      },
    },
  },
  plugins: [],
};
