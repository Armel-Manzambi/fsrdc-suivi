/*
 * Service worker minimal (§7.3, PWA).
 *
 * Parti pris volontairement restrictif : **seules les ressources statiques**
 * sont mises en cache. Les pages ne le sont jamais.
 *
 * Servir une page de suivi depuis un cache afficherait des échéances et des
 * statuts périmés sans que rien ne le signale — exactement le défaut que cette
 * application corrige. Sur une liaison lente (§8), le gain se joue de toute
 * façon sur la feuille de style, les polices et les images, pas sur le HTML.
 */

const VERSION = 'fsrdc-suivi-v1';

/*
 * Aucune liste de préchargement, et mise en cache **uniquement à l'usage**.
 *
 * En production, les fichiers statiques portent un nom incluant l'empreinte de
 * leur contenu (ManifestStaticFilesStorage) : une feuille de style modifiée
 * change d'URL, donc le cache ne peut pas servir une version périmée. Une liste
 * de chemins figés, elle, ne correspondrait plus à rien après le premier
 * déploiement — et c'est précisément ce qui rendrait une mise à jour invisible.
 */

self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (evenement) => {
  // Purge des caches d'anciennes versions : sans cela, une mise à jour de la
  // feuille de style resterait invisible pour les postes déjà installés.
  evenement.waitUntil(
    caches.keys().then((noms) =>
      Promise.all(noms.filter((nom) => nom !== VERSION).map((nom) => caches.delete(nom)))
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (evenement) => {
  const requete = evenement.request;

  // Tout ce qui n'est pas une lecture de ressource statique va directement au
  // réseau : formulaires, pages, exports, téléchargements de pièces jointes.
  if (requete.method !== 'GET' || !requete.url.includes('/static/')) {
    return;
  }

  evenement.respondWith(
    caches.match(requete).then((enCache) => {
      if (enCache) {
        return enCache;
      }
      return fetch(requete).then((reponse) => {
        if (reponse.ok) {
          const copie = reponse.clone();
          caches.open(VERSION).then((cache) => cache.put(requete, copie));
        }
        return reponse;
      });
    })
  );
});
