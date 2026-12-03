import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  serverExternalPackages: ["glpk.js"],
  experimental: {
    optimizePackageImports: ["lucide-react", "radix-ui", "@tanstack/react-table"],
  },
  async redirects() {
    return [
      { source: "/week/:n/:page(dfs|optimize|players)/fd/:rest*", destination: "/week/:n/:page/dk/:rest*", permanent: false },
    ];
  },
  turbopack: {},
  webpack: (config) => {
    config.experiments = { ...config.experiments, asyncWebAssembly: true };
    return config;
  },
};

export default nextConfig;
