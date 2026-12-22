module.exports = {
  root: true,
  env: { browser: true, es2020: true },
  parser: '@typescript-eslint/parser',
  plugins: ['react-refresh'],
  extends: ['eslint:recommended', 'plugin:@typescript-eslint/recommended', 'plugin:react-hooks/recommended'],
  ignorePatterns: ['dist', '.eslintrc.cjs', 'src/api/schema.d.ts', 'playwright-report', 'test-results'],
  rules: { 'react-refresh/only-export-components': ['warn', { allowConstantExport: true }] },
}
