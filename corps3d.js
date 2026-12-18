// Modele 3D du personnage (.glb) pour la carte « Corps » de l'overlay de telemetrie.
// Lecteur glTF binaire et rendu WebGL minimaux, sans bibliotheque : la geometrie seule,
// dessinee en hologramme (contour lumineux, balayage, lignes) qui tourne lentement.
// Les textures et l'animation sont ignorees ; un modele avec squelette est montre dans sa pose de repos.
"use strict";
const Corps3D = (() => {
  // --- Matrices 4x4 en colonnes (convention glTF et WebGL) ---
  const ident = () => [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1];
  function mul(a, b){
    const o = new Array(16);
    for(let c = 0; c < 4; c++) for(let r = 0; r < 4; r++){
      let s = 0;
      for(let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k];
      o[c * 4 + r] = s;
    }
    return o;
  }
  function trs(t = [0,0,0], q = [0,0,0,1], s = [1,1,1]){
    const [x, y, z, w] = q;
    return [
      (1 - 2*(y*y + z*z)) * s[0], (2*(x*y + z*w)) * s[0], (2*(x*z - y*w)) * s[0], 0,
      (2*(x*y - z*w)) * s[1], (1 - 2*(x*x + z*z)) * s[1], (2*(y*z + x*w)) * s[1], 0,
      (2*(x*z + y*w)) * s[2], (2*(y*z - x*w)) * s[2], (1 - 2*(x*x + y*y)) * s[2], 0,
      t[0], t[1], t[2], 1,
    ];
  }
  function perspective(fov, aspect, pres, loin){
    const f = 1 / Math.tan(fov / 2), nf = 1 / (pres - loin);
    return [f / aspect,0,0,0, 0,f,0,0, 0,0,(loin + pres) * nf,-1, 0,0,2 * loin * pres * nf,0];
  }

  // --- Lecture du .glb ---
  const COMPOSANTES = {SCALAR:1, VEC2:2, VEC3:3, VEC4:4, MAT4:16};
  const TYPES = {5120:Int8Array, 5121:Uint8Array, 5122:Int16Array, 5123:Uint16Array, 5125:Uint32Array, 5126:Float32Array};

  function lireGlb(octets){
    const dv = new DataView(octets);
    if(octets.byteLength < 20 || dv.getUint32(0, true) !== 0x46546C67) throw new Error("ce n'est pas un fichier .glb");
    if(dv.getUint32(4, true) !== 2) throw new Error("glTF 2.0 requis");
    let json = null, bin = null;
    for(let o = 12; o + 8 <= octets.byteLength;){
      const long = dv.getUint32(o, true), type = dv.getUint32(o + 4, true);
      if(type === 0x4E4F534A) json = JSON.parse(new TextDecoder().decode(new Uint8Array(octets, o + 8, long)));
      else if(type === 0x004E4942) bin = new Uint8Array(octets, o + 8, long);
      o += 8 + long;
    }
    if(!json) throw new Error("fichier .glb incomplet");
    const requis = json.extensionsRequired || [];
    if(requis.some(e => /draco|meshopt|quantization/i.test(e)))
      throw new Error("modèle compressé : réexporte-le sans compression (Draco décoché)");
    return {json, bin};
  }

  function accesseur(g, i){
    const a = g.json.accessors[i], n = COMPOSANTES[a.type], Type = TYPES[a.componentType];
    const sortie = new Type(a.count * n);
    if(a.bufferView == null) return {donnees:sortie, n};  // accesseur vide (zeros)
    const vue = g.json.bufferViews[a.bufferView];
    if((vue.buffer || 0) !== 0 || !g.bin) throw new Error("tampon externe non pris en charge : exporte en .glb (un seul fichier)");
    const debut = g.bin.byteOffset + (vue.byteOffset || 0) + (a.byteOffset || 0);
    const taille = Type.BYTES_PER_ELEMENT, pas = vue.byteStride || n * taille;
    if((!vue.byteStride || vue.byteStride === n * taille) && debut % taille === 0)
      return {donnees:new Type(g.bin.buffer, debut, a.count * n), n};
    const dv = new DataView(g.bin.buffer);
    const lire = {5120:"getInt8", 5121:"getUint8", 5122:"getInt16", 5123:"getUint16", 5125:"getUint32", 5126:"getFloat32"}[a.componentType];
    for(let e = 0; e < a.count; e++)
      for(let c = 0; c < n; c++) sortie[e * n + c] = dv[lire](debut + e * pas + c * taille, true);
    return {donnees:sortie, n};
  }

  // Toutes les surfaces triangulees de la scene, ramenees dans le repere du monde et fusionnees.
  // Les exports StarBreaker partagent de grands tampons de sommets entre beaucoup de noeuds, dont chacun
  // n'utilise qu'une petite partie : on ne garde, par noeud, que les sommets que ses triangles utilisent.
  function geometrie(g){
    const blocs = [];
    let nbSommets = 0, nbIndices = 0;
    const cache = new Map(), marques = new Map();
    const lire = i => { if(!cache.has(i)) cache.set(i, accesseur(g, i).donnees); return cache.get(i); };
    let generation = 0;
    const scene = g.json.scenes ? g.json.scenes[g.json.scene || 0] : {nodes:(g.json.nodes || []).map((_, i) => i)};
    function visiter(i, parent){
      const nd = g.json.nodes[i];
      const m = mul(parent, nd.matrix || trs(nd.translation, nd.rotation, nd.scale));
      const parTampon = new Map();
      if(nd.mesh != null) for(const p of g.json.meshes[nd.mesh].primitives){
        if((p.mode ?? 4) !== 4 || p.attributes.POSITION == null) continue;
        const P = lire(p.attributes.POSITION);
        if(!(P instanceof Float32Array)) continue;
        const nbs = P.length / 3;
        const I = p.indices != null ? lire(p.indices) : Uint32Array.from({length:nbs}, (_, k) => k);
        const cle = `${p.attributes.POSITION}/${p.attributes.NORMAL}`;
        let bloc = parTampon.get(cle);
        if(!bloc){
          let N = p.attributes.NORMAL != null ? lire(p.attributes.NORMAL) : null;
          if(!(N instanceof Float32Array)) N = normales(P, I);
          // marque[v] === generation : sommet v deja pris par ce bloc, a la place nouveau[v]
          if(!marques.has(cle)) marques.set(cle, {marque:new Int32Array(nbs), nouveau:new Uint32Array(nbs)});
          bloc = {m, P, N, ...marques.get(cle), generation:++generation, utilises:[], indices:[]};
          parTampon.set(cle, bloc);
          blocs.push(bloc);
        }
        const local = new Uint32Array(I.length);
        for(let j = 0; j < I.length; j++){
          const v = I[j];
          if(v >= nbs) continue;
          if(bloc.marque[v] !== bloc.generation){
            bloc.marque[v] = bloc.generation;
            bloc.nouveau[v] = bloc.utilises.length;
            bloc.utilises.push(v);
          }
          local[j] = bloc.nouveau[v];
        }
        bloc.indices.push(local);
        nbIndices += I.length;
      }
      for(const c of nd.children || []) visiter(c, m);
    }
    for(const i of scene.nodes || []) visiter(i, ident());
    if(!nbIndices) throw new Error("aucun maillage trouvé dans le modèle");
    for(const b of blocs) nbSommets += b.utilises.length;
    const pos = new Float32Array(nbSommets * 3), nor = new Float32Array(nbSommets * 3), idx = new Uint32Array(nbIndices);
    let s = 0, k = 0;
    for(const {m, P, N, utilises, indices} of blocs){
      const base = s / 3;
      for(const liste of indices) for(let j = 0; j < liste.length; j++) idx[k++] = liste[j] + base;
      for(const u of utilises){
        const v = u * 3;
        const x = P[v], y = P[v+1], z = P[v+2];
        pos[s] = m[0]*x + m[4]*y + m[8]*z + m[12];
        pos[s+1] = m[1]*x + m[5]*y + m[9]*z + m[13];
        pos[s+2] = m[2]*x + m[6]*y + m[10]*z + m[14];
        const a = N[v], b = N[v+1], c = N[v+2];
        const nx = m[0]*a + m[4]*b + m[8]*c, ny = m[1]*a + m[5]*b + m[9]*c, nz = m[2]*a + m[6]*b + m[10]*c;
        const l = Math.hypot(nx, ny, nz) || 1;
        nor[s] = nx / l; nor[s+1] = ny / l; nor[s+2] = nz / l;
        s += 3;
      }
    }
    return {pos, nor, idx};
  }

  function normales(P, I){
    const N = new Float32Array(P.length);
    for(let k = 0; k + 2 < I.length; k += 3){
      const [a, b, c] = [I[k] * 3, I[k+1] * 3, I[k+2] * 3];
      const u = [P[b]-P[a], P[b+1]-P[a+1], P[b+2]-P[a+2]], v = [P[c]-P[a], P[c+1]-P[a+1], P[c+2]-P[a+2]];
      const n = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]];
      for(const s of [a, b, c]) for(let j = 0; j < 3; j++) N[s + j] += n[j];
    }
    return N;
  }

  // Ramene le modele a une hauteur de 2 (de -1 a 1), centre sur l'axe vertical.
  function cadrer(pos, sphere){
    const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
    for(let i = 0; i < pos.length; i += 3) for(let j = 0; j < 3; j++){
      if(pos[i+j] < min[j]) min[j] = pos[i+j];
      if(pos[i+j] > max[j]) max[j] = pos[i+j];
    }
    const centre = [0, 1, 2].map(j => (min[j] + max[j]) / 2);
    let echelle = 2 / Math.max(max[1] - min[1], 1e-6);
    if(sphere){
      let r = 0;
      for(let i = 0; i < pos.length; i += 3) r = Math.max(r, Math.hypot(pos[i] - centre[0], pos[i+1] - centre[1], pos[i+2] - centre[2]));
      echelle = 1 / Math.max(r, 1e-6);
    }
    let rayon = 0;
    for(let i = 0; i < pos.length; i += 3){
      for(let j = 0; j < 3; j++) pos[i+j] = (pos[i+j] - centre[j]) * echelle;
      rayon = Math.max(rayon, Math.hypot(pos[i], pos[i+2]));
    }
    return rayon;  // rayon horizontal, pour que le modele tienne aussi en largeur en tournant
  }

  // --- Rendu ---
  const SOMMETS = `
attribute vec3 aPos; attribute vec3 aNor;
uniform mat4 uProj, uVue; uniform mat3 uRot;
varying vec3 vN; varying vec3 vV; varying float vY;
void main(){
  vec4 p = uVue * vec4(aPos, 1.0);
  vN = uRot * aNor; vV = -p.xyz; vY = aPos.y;
  gl_Position = uProj * p;
}`;
  const PIXELS = `
precision mediump float;
uniform vec3 uTeinte; uniform float uT; uniform float uPouls;
varying vec3 vN; varying vec3 vV; varying float vY;
void main(){
  vec3 n = normalize(vN), v = normalize(vV);
  float face = abs(dot(n, v));                       // abs : les normales inversees restent visibles
  float contour = pow(1.0 - face, 2.2);
  float lumiere = max(dot(n, normalize(vec3(-0.4, 0.7, 0.6))), 0.0) * 0.3;
  float balayage = exp(-pow((vY - (mod(uT * 0.35, 2.6) - 1.3)) * 14.0, 2.0)) * 0.7;
  float lignes = 0.82 + 0.18 * sin(gl_FragCoord.y * 1.4);
  float i = (0.1 + lumiere + contour * 1.25 + balayage) * lignes * uPouls;
  gl_FragColor = vec4(uTeinte * i, 1.0);
}`;

  function compiler(gl, type, source){
    const s = gl.createShader(type);
    gl.shaderSource(s, source);
    gl.compileShader(s);
    if(!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }

  // options.vaisseau : cadrage sur la sphere englobante, camera au-dessus, rotation plus lente.
  function creer(canvas, options = {}){
    const vaisseau = !!options.vaisseau;
    const opts = {antialias:true, alpha:false, premultipliedAlpha:false, powerPreference:"low-power"};
    const gl = canvas.getContext("webgl2", opts) || canvas.getContext("webgl", opts);
    if(!gl) throw new Error("WebGL indisponible");
    const webgl2 = !!window.WebGL2RenderingContext && gl instanceof WebGL2RenderingContext;
    if(!webgl2 && !gl.getExtension("OES_element_index_uint")) throw new Error("WebGL trop ancien");
    const prog = gl.createProgram();
    gl.attachShader(prog, compiler(gl, gl.VERTEX_SHADER, SOMMETS));
    gl.attachShader(prog, compiler(gl, gl.FRAGMENT_SHADER, PIXELS));
    gl.linkProgram(prog);
    if(!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
    const u = n => gl.getUniformLocation(prog, n);
    const U = {proj:u("uProj"), vue:u("uVue"), rot:u("uRot"), teinte:u("uTeinte"), t:u("uT"), pouls:u("uPouls")};
    const A = {pos:gl.getAttribLocation(prog, "aPos"), nor:gl.getAttribLocation(prog, "aNor")};

    const etat = {modele:null, rayon:1, teinte:[0.25, 0.71, 0.94], cible:[0.25, 0.71, 0.94], critique:false,
                  url:null, boucle:0, dernier:0, angle:0, mvp:null, apres:null};

    function tampon(cible, donnees){
      const b = gl.createBuffer();
      gl.bindBuffer(cible, b);
      gl.bufferData(cible, donnees, gl.STATIC_DRAW);
      return b;
    }

    async function charger(url){
      if(url === etat.url) return;
      etat.url = url;
      const reponse = await fetch(url);
      if(!reponse.ok) throw new Error("fichier introuvable");
      const geo = geometrie(lireGlb(await reponse.arrayBuffer()));
      if(etat.url !== url) return;  // un autre fichier a ete choisi entre-temps
      etat.rayon = cadrer(geo.pos, vaisseau);
      if(etat.modele) for(const b of etat.modele.tampons) gl.deleteBuffer(b);
      etat.modele = {nb:geo.idx.length,
        tampons:[tampon(gl.ARRAY_BUFFER, geo.pos), tampon(gl.ARRAY_BUFFER, geo.nor), tampon(gl.ELEMENT_ARRAY_BUFFER, geo.idx)]};
      demarrer();
    }

    function dessiner(t){
      const r = window.devicePixelRatio || 1;
      const l = Math.max(1, Math.round(canvas.clientWidth * r)), h = Math.max(1, Math.round(canvas.clientHeight * r));
      if(canvas.width !== l || canvas.height !== h){ canvas.width = l; canvas.height = h; }
      gl.viewport(0, 0, l, h);
      gl.clearColor(0, 0, 0, 1);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      if(!etat.modele) return;
      // Distance de camera : le modele (hauteur 2, rayon horizontal etat.rayon) tient en entier.
      const fov = 0.5, aspect = l / h, demi = Math.tan(fov / 2);
      const d = vaisseau ? 0.82 / (demi * Math.min(1, aspect)) + 0.2
                         : Math.max(1.06 / demi, etat.rayon * 1.06 / (demi * aspect)) + etat.rayon;
      const c = Math.cos(etat.angle), s = Math.sin(etat.angle);
      const rot = [c,0,-s,0, 0,1,0,0, s,0,c,0, 0,0,0,1];
      // Vaisseau : vu de trois quarts, d'un peu au-dessus.
      const pente = vaisseau ? 0.42 : 0, ct = Math.cos(pente), st = Math.sin(pente);
      const inclinaison = [1,0,0,0, 0,ct,st,0, 0,-st,ct,0, 0,0,0,1];
      const vue = mul([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,-d,1], mul(inclinaison, rot));
      for(let j = 0; j < 3; j++) etat.teinte[j] += (etat.cible[j] - etat.teinte[j]) * 0.08;
      gl.useProgram(prog);
      const proj = perspective(fov, aspect, 0.05, d + etat.rayon * 4 + 4);
      etat.mvp = mul(proj, vue);  // pour projeter() : dessin cale sur le modele (anneau des boucliers)
      gl.uniformMatrix4fv(U.proj, false, proj);
      gl.uniformMatrix4fv(U.vue, false, vue);
      const r3 = mul(inclinaison, rot);
      gl.uniformMatrix3fv(U.rot, false, [r3[0],r3[1],r3[2], r3[4],r3[5],r3[6], r3[8],r3[9],r3[10]]);
      gl.uniform3fv(U.teinte, etat.teinte);
      gl.uniform1f(U.t, t / 1000);
      gl.uniform1f(U.pouls, etat.critique ? 0.72 + 0.28 * Math.sin(t / 1000 * 5.7) : 1);
      gl.enable(gl.DEPTH_TEST);
      const [bp, bn, bi] = etat.modele.tampons;
      gl.bindBuffer(gl.ARRAY_BUFFER, bp);
      gl.enableVertexAttribArray(A.pos);
      gl.vertexAttribPointer(A.pos, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, bn);
      gl.enableVertexAttribArray(A.nor);
      gl.vertexAttribPointer(A.nor, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, bi);
      gl.drawElements(gl.TRIANGLES, etat.modele.nb, gl.UNSIGNED_INT, 0);
    }

    // 30 images/s au plus, et rien quand la carte est cachee : le jeu garde la carte graphique.
    function image(t){
      etat.boucle = requestAnimationFrame(image);
      if(t - etat.dernier < 33 || !canvas.offsetParent || document.hidden) return;
      etat.angle += Math.min(t - etat.dernier, 200) / 1000 * (2 * Math.PI / (vaisseau ? 30 : 20));  // un tour en 20 ou 30 s
      etat.dernier = t;
      dessiner(t);
      if(etat.apres) try { etat.apres(); } catch(e) {}
    }
    function demarrer(){ if(!etat.boucle) etat.boucle = requestAnimationFrame(image); }

    return {
      charger,
      // Point du modele (repere cadre : rayon 1, avant du vaisseau vers -Z, droite vers +X)
      // -> position dans le canvas en pixels CSS, et profondeur w (plus grand = plus loin).
      projeter(x, y, z){
        const m = etat.mvp;
        if(!m || !etat.modele || !etat.boucle) return null;
        const cx = m[0]*x + m[4]*y + m[8]*z + m[12], cy = m[1]*x + m[5]*y + m[9]*z + m[13];
        const w = m[3]*x + m[7]*y + m[11]*z + m[15];
        if(w <= 0) return null;
        return {x:(cx / w * 0.5 + 0.5) * canvas.clientWidth, y:(0.5 - cy / w * 0.5) * canvas.clientHeight, w};
      },
      // Fonction appelee apres chaque image dessinee (meme rythme que le modele).
      surImage(fn){ etat.apres = fn; },
      // Couleur de l'hologramme (r, g, b entre 0 et 1) ; critique : il pulse.
      teinte(rgb, critique){ etat.cible = rgb; etat.critique = !!critique; },
      arreter(){
        cancelAnimationFrame(etat.boucle);
        etat.boucle = 0;
        etat.url = null;
        etat.mvp = null;
      },
    };
  }

  return {creer, lireGlb, geometrie};
})();
