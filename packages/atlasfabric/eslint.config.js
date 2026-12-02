import tseslint from "typescript-eslint";
import reactHooks from "eslint-plugin-react-hooks";

// 与 packages/console 同构的 flat config（K2 一致性：两包同一 lint 形态）。
export default tseslint.config(
  { ignores: ["dist", "node_modules"] },
  ...tseslint.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    plugins: { "react-hooks": reactHooks },
    rules: {
      ...reactHooks.configs.recommended.rules,
      // `_` 前缀 = 有意不用的形参（测试 mock 签名占位）。
      "@typescript-eslint/no-unused-vars": ["error", { argsIgnorePattern: "^_", varsIgnorePattern: "^_" }],
    },
  },
);
