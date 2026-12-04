import { ProductPage } from "./features/product/ProductPage";

export default function App() {
  return (
    <main>
      <h1>AtlasFabric Console</h1>
      <ProductPage />
      <footer data-testid="dist-version">dist {__APP_VERSION__}</footer>
    </main>
  );
}
