const liste = document.getElementById("direct-liste");
const nb = document.getElementById("direct-nb");
const alertes = document.getElementById("direct-alerte");
let vues = 0;
let nAlertes = 0;

const source = new EventSource("/admin/flux");
function ligne(texte) {
  const li = document.createElement("li");
  li.textContent = texte;
  liste.prepend(li);
  while (liste.children.length > 20) liste.removeChild(liste.lastChild);
}
source.addEventListener("commandes-enrichies", (ev) => {
  const c = JSON.parse(ev.data);
  vues += 1;
  nb.textContent = String(vues);
  const segment = c.nom_segment || "segment inconnu";
  ligne(`${c.customer_city || "?"} (${c.customer_state || "?"}) · ${c.montant} R$ · ${segment}`);
});
source.addEventListener("alertes", (ev) => {
  const c = JSON.parse(ev.data);
  nAlertes += 1;
  alertes.textContent = String(nAlertes);
  ligne(`Alerte ${c.customer_state} · ${c.montant} R$`);
});
source.addEventListener("indicateurs-minute", (ev) => {
  const c = JSON.parse(ev.data);
  ligne(`Minute ${c.etat} / ${c.segment} · ${c.nb_commandes} commandes · panier ${c.panier_moyen}`);
});
