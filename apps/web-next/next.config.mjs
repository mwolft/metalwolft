/** @type {import('next').NextConfig} */
import { fileURLToPath } from "node:url";

const appRoot = fileURLToPath(new URL(".", import.meta.url));

function getCspApiOrigin() {
  const apiUrl = process.env.NEXT_PUBLIC_API_URL?.trim();

  if (!apiUrl) {
    return "http://127.0.0.1:3001";
  }

  try {
    return new URL(apiUrl).origin;
  } catch {
    return "http://127.0.0.1:3001";
  }
}

function buildContentSecurityPolicy({ allowInlineScripts = true, reportEndpoint } = {}) {
  const apiOrigin = getCspApiOrigin();
  const scriptSources = [
    "'self'",
    ...(allowInlineScripts ? ["'unsafe-inline'"] : []),
    "https://www.googletagmanager.com",
    "https://accounts.google.com/gsi/client",
    "https://js.stripe.com",
    "https://*.js.stripe.com",
    "https://maps.googleapis.com",
    "https://*.paypal.com",
    "https://*.paypalobjects.com",
    "https://*.venmo.com"
  ];
  const directives = [
    "default-src 'self'",
    "base-uri 'self'",
    "object-src 'none'",
    "form-action 'self'",
    "frame-ancestors 'self'",
    `script-src ${scriptSources.join(" ")}`,
    "style-src 'self' 'unsafe-inline' https://accounts.google.com https://*.paypal.com https://*.paypalobjects.com https://*.venmo.com",
    "img-src 'self' data: blob: https://accounts.google.com https://res.cloudinary.com https://www.google.es https://www.googletagmanager.com https://*.stripe.com https://*.paypal.com https://*.paypalobjects.com https://*.venmo.com",
    "font-src 'self' data:",
    `connect-src 'self' blob: ${apiOrigin} https://accounts.google.com https://www.googletagmanager.com https://www.google-analytics.com https://region1.google-analytics.com https://region1.analytics.google.com https://api.stripe.com https://maps.googleapis.com https://res.cloudinary.com https://*.paypal.com https://*.paypalobjects.com https://*.venmo.com`,
    "frame-src 'self' https://accounts.google.com https://js.stripe.com https://*.js.stripe.com https://hooks.stripe.com https://*.paypal.com https://*.paypalobjects.com https://*.venmo.com",
    "child-src 'self' https://*.paypal.com https://*.paypalobjects.com https://*.venmo.com",
    "media-src 'self' blob: https://res.cloudinary.com"
  ];

  if (allowInlineScripts && process.env.NODE_ENV !== "production") {
    directives[5] += " 'unsafe-eval'";
  }

  if (reportEndpoint) {
    directives.push(`report-uri ${reportEndpoint}`);
    directives.push("report-to mw-csp");
  }

  return directives.join("; ");
}

const nextConfig = {
  distDir: process.env.MW_CACHE_VALIDATION_BUILD === "1" ? ".next-cache-validation" : ".next",
  reactStrictMode: true,
  webpack(config) {
    config.resolve.alias = { ...config.resolve.alias, "@": appRoot };
    return config;
  },
  images: {
    remotePatterns: [
      {
        protocol: "https",
        hostname: "res.cloudinary.com"
      }
    ]
  },
  async redirects() {
    return [
      {
        source: "/rejas-para-ventanas/reja-fija-poole",
        destination: "/rejas-para-ventanas/reja-fija-essex",
        statusCode: 301
      },
      {
        source: "/rejas/rejas-para-ventanas-pittsburgh",
        destination: "/rejas-para-ventanas/reja-fija-pittsburgh",
        permanent: true
      },
      {
        source: "/rejas/rejas-para-ventanas-livingston",
        destination: "/rejas-para-ventanas/reja-fija-livingston",
        permanent: true
      },
      {
        source: "/rejas/rejas-para-ventanas-lancaster",
        destination: "/rejas-para-ventanas/reja-fija-lancaster",
        permanent: true
      },
      {
        source: "/rejas/rejas-para-ventanas-essex",
        destination: "/rejas-para-ventanas/reja-fija-essex",
        permanent: true
      },
      {
        source: "/favicon.ico",
        destination: "/icon.png",
        permanent: false
      },
      {
        source: "/politica-devoluciones",
        destination: "/politica-devolucion",
        permanent: true
      },
      {
        source: "/politica-de-cookies",
        destination: "/politica-cookies",
        permanent: true
      },
      {
        source: "/politica-cambios",
        destination: "/cambios-politica-cookies",
        permanent: true
      },
      {
        source: "/licencia",
        destination: "/license",
        permanent: true
      }
    ];
  },
  async headers() {
    const headers = [
      {
        key: "Content-Security-Policy",
        value: buildContentSecurityPolicy()
      },
      {
        key: "X-Frame-Options",
        value: "SAMEORIGIN"
      },
      {
        key: "Cross-Origin-Opener-Policy",
        value: "same-origin-allow-popups"
      }
    ];

    if (process.env.NODE_ENV === "production") {
      headers.push({
        key: "Strict-Transport-Security",
        value: "max-age=63072000; includeSubDomains"
      });
      const reportEndpoint = `${getCspApiOrigin()}/api/security/csp-report`;
      headers.push({
        key: "Content-Security-Policy-Report-Only",
        value: buildContentSecurityPolicy({
          allowInlineScripts: false,
          reportEndpoint
        })
      });
      headers.push({
        key: "Reporting-Endpoints",
        value: `mw-csp="${reportEndpoint}"`
      });
    }

    return [
      {
        source: "/:path*",
        headers
      },
      ...["/login", "/registro", "/mi-cuenta"].map((source) => ({
        source,
        headers: [{ key: "Referrer-Policy", value: "strict-origin-when-cross-origin" }]
      })),
      {
        source: "/fotos-clientes",
        headers: [
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "X-Robots-Tag", value: "noindex, nofollow, noarchive" }
        ]
      }
    ];
  }
};

export default nextConfig;
