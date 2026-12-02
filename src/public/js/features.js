// Free up space and Similar videos. Added to the page by the server; talks to the app through window.ClustrivaApp.
window.ClustrivaFeatures=window.ClustrivaFeatures||{};
(()=>{
  const A=window.ClustrivaApp;
  if(!A)return;
  const F=window.ClustrivaFeatures;

  /* translations */
  const TABLE=[
    ['Free up space','Libérer de l’espace','Liberar espacio','释放空间'],
    ['Similar videos','Vidéos similaires','Vídeos similares','相似视频'],
    ['Bring back room on your disk','Récupérez de la place','Recupere espacio','腾出磁盘空间'],
    ['See what takes space, then remove only what you choose.','Voyez ce qui prend de la place, puis supprimez seulement ce que vous choisissez.','Vea qué ocupa espacio y quite solo lo que elija.','查看占用空间的内容，只删除您选择的部分。'],
    ['Look at my disk','Analyser mon disque','Analizar mi disco','分析我的磁盘'],
    ['Look at another folder','Analyser un autre dossier','Analizar otra carpeta','分析其他文件夹'],
    ['Looking around. Nothing is changed.','Analyse en cours. Rien n’est modifié.','Analizando. No se cambia nada.','正在查看，不会更改任何内容。'],
    ['{count} files checked','{count} fichiers vérifiés','{count} archivos comprobados','已检查 {count} 个文件'],
    ['Cancel','Annuler','Cancelar','取消'],
    ['Free','Libre','Libre','可用'],
    ['Used','Utilisé','Usado','已用'],
    ['of {total}','sur {total}','de {total}','共 {total}'],
    ['Files Clustriva set aside','Fichiers mis de côté par Clustriva','Archivos apartados por Clustriva','Clustriva 已移开的文件'],
    ['{files} files, {size}. Emptying frees the space and ends Undo for them.','{files} fichiers, {size}. Les vider libère la place et met fin à l’annulation.','{files} archivos, {size}. Vaciarlos libera espacio y ya no se podrá deshacer.','{files} 个文件，{size}。清空后释放空间，且无法再撤销。'],
    ['Nothing is being kept aside.','Aucun fichier mis de côté.','No hay archivos apartados.','没有移开的文件。'],
    ['Empty','Vider','Vaciar','清空'],
    ['Move to Recycle Bin','Mettre à la corbeille','Mover a la papelera','移到回收站'],
    ['Delete permanently','Supprimer définitivement','Eliminar para siempre','永久删除'],
    ['How to remove','Comment supprimer','Cómo quitar','删除方式'],
    ['Suggestions','Suggestions','Sugerencias','建议'],
    ['All','Tout','Todo','全部'],
    ['Build folders','Dossiers de compilation','Carpetas de compilación','构建文件夹'],
    ['Junk','Fichiers inutiles','Archivos basura','垃圾文件'],
    ['AI tool leftovers','Restes d’outils d’IA','Restos de herramientas de IA','AI 工具残留'],
    ['Nothing to suggest here.','Rien à suggérer ici.','Nada que sugerir aquí.','这里没有建议。'],
    ['Safe','Sans risque','Seguro','安全'],
    ['Check first','À vérifier','Revisar antes','请先检查'],
    ['Careful','Prudence','Cuidado','谨慎'],
    ['Do not delete','Ne pas supprimer','No borrar','请勿删除'],
    ['Used recently','Utilisé récemment','Usado hace poco','最近使用过'],
    ['Select safe ones','Choisir les sans risque','Elegir los seguros','选择安全项'],
    ['Clear selection','Effacer la sélection','Quitar selección','清除选择'],
    ['{count} chosen, {size}','{count} choisis, {size}','{count} elegidos, {size}','已选 {count} 项，{size}'],
    ['Remove','Supprimer','Quitar','删除'],
    ['Where the space goes','Où va la place','En qué se va el espacio','空间用在哪里'],
    ['Biggest folders','Plus gros dossiers','Carpetas más grandes','最大的文件夹'],
    ['Biggest files','Plus gros fichiers','Archivos más grandes','最大的文件'],
    ['Everything else','Le reste','Lo demás','其他'],
    ['Remove these items?','Supprimer ces éléments ?','¿Quitar estos elementos?','删除这些项目？'],
    ['They go to the Recycle Bin, so you can still get them back until you empty it.','Ils vont à la corbeille : vous pouvez les récupérer tant qu’elle n’est pas vidée.','Van a la papelera: puede recuperarlos mientras no la vacíe.','它们会移到回收站，清空回收站前可以找回。'],
    ['They are deleted at once and cannot be brought back.','Ils sont supprimés immédiatement et ne peuvent pas être récupérés.','Se eliminan al instante y no se pueden recuperar.','它们会立即删除，无法找回。'],
    ['Are you completely sure?','Êtes-vous absolument sûr ?','¿Está completamente seguro?','您确定吗？'],
    ['This cannot be undone.','Cette action est irréversible.','No se puede deshacer.','此操作无法撤销。'],
    ['Yes, delete forever','Oui, supprimer définitivement','Sí, eliminar para siempre','是，永久删除'],
    ['Continue','Continuer','Continuar','继续'],
    ['Items','Éléments','Elementos','项目'],
    ['Size','Taille','Tamaño','大小'],
    ['{count} removed, {size} freed.','{count} supprimés, {size} libérés.','{count} quitados, {size} liberados.','已删除 {count} 项，释放 {size}。'],
    ['{count} moved to the Recycle Bin ({size}). Empty the bin to free the space.','{count} déplacés à la corbeille ({size}). Videz-la pour libérer la place.','{count} movidos a la papelera ({size}). Vacíela para liberar espacio.','已将 {count} 项移到回收站（{size}）。清空回收站即可释放空间。'],
    ['{count} could not be removed.','{count} n’ont pas pu être supprimés.','No se pudieron quitar {count}.','有 {count} 项无法删除。'],
    ['The same footage at another size or quality.','La même vidéo dans une autre taille ou qualité.','El mismo vídeo con otro tamaño o calidad.','相同内容的不同尺寸或画质版本。'],
    ['Which videos should Clustriva compare?','Quelles vidéos Clustriva doit-il comparer ?','¿Qué vídeos debe comparar Clustriva?','要比较哪些视频？'],
    ['It compares sample frames and exact copies. Nothing moves unless you tick a group.','Il compare des images échantillons et les copies exactes. Rien ne bouge sans coche.','Compara fotogramas de muestra y copias exactas. Nada se mueve sin marcar.','比较抽样画面和完全相同的副本。不勾选就不会移动。'],
    ['Choose a folder','Choisir un dossier','Elegir una carpeta','选择文件夹'],
    ['Comparing videos. This can take a while.','Comparaison des vidéos. Cela peut prendre du temps.','Comparando vídeos. Puede tardar.','正在比较视频，可能需要一些时间。'],
    ['Video comparison needs FFmpeg. Install it from Settings.','La comparaison vidéo nécessite FFmpeg. Installez-le depuis les réglages.','Comparar vídeos requiere FFmpeg. Instálelo en Ajustes.','比较视频需要 FFmpeg，请在设置中安装。'],
    ['No similar videos found.','Aucune vidéo similaire trouvée.','No se encontraron vídeos similares.','未找到相似视频。'],
    ['The scan could not finish.','L’analyse n’a pas pu se terminer.','El análisis no pudo terminar.','扫描未能完成。'],
    ['{count} groups of similar videos','{count} groupes de vidéos similaires','{count} grupos de vídeos similares','{count} 组相似视频'],
    ['{count} files could not be read as video.','{count} fichiers illisibles comme vidéo.','{count} archivos no se pudieron leer como vídeo.','{count} 个文件无法作为视频读取。'],
    ['Set aside the others','Mettre les autres de côté','Apartar los demás','移开其余文件'],
    ['Will keep','À conserver','Se conservará','将保留'],
    ['Keep this one','Garder celui-ci','Conservar este','保留这个'],
    ['Best copy','Meilleure copie','Mejor copia','最佳副本'],
    ['1 group of similar videos','1 groupe de vidéos similaires','1 grupo de vídeos similares','1 组相似视频'],
    ['Identical copy','Copie identique','Copia idéntica','完全相同'],
    ['Near identical','Presque identique','Casi idéntico','几乎相同'],
    ['Likely the same','Probablement la même','Probablemente igual','可能相同'],
    ['Already set aside','Déjà mis de côté','Ya apartado','已移开'],
    ['Set aside {count} files','Mettre {count} fichiers de côté','Apartar {count} archivos','移开 {count} 个文件'],
    ['Set aside similar videos?','Mettre les vidéos similaires de côté ?','¿Apartar los vídeos similares?','移开相似视频？'],
    ['The video you keep stays in place. The others go to a holding folder and can be restored.','La vidéo conservée reste en place. Les autres vont dans un dossier d’attente et peuvent être restaurées.','El vídeo conservado se queda. Los demás van a una carpeta de espera y se pueden restaurar.','保留的视频留在原处，其余移到暂存文件夹，可以恢复。'],
    ['Set aside','Mettre de côté','Apartar','移开'],
    ['{count} files set aside.','{count} fichiers mis de côté.','{count} archivos apartados.','已移开 {count} 个文件。'],
    ['Undo','Annuler l’action','Deshacer','撤销'],
    ['{count} files restored.','{count} fichiers restaurés.','{count} archivos restaurados.','已恢复 {count} 个文件。'],
    ['Free the space for good','Libérer la place pour de bon','Liberar el espacio definitivamente','彻底释放空间'],
    ['Folders and files','Dossiers et fichiers','Carpetas y archivos','文件夹和文件'],
    ['JavaScript packages. Reinstalled with npm install.','Paquets JavaScript. Réinstallés avec npm install.','Paquetes de JavaScript. Se reinstalan con npm install.','JavaScript 依赖包，可用 npm install 重新安装。'],
    ['Build output. Rebuilt from the source.','Résultat de compilation. Reconstruit depuis le code.','Salida de compilación. Se reconstruye desde el código.','构建产物，可从源码重新生成。'],
    ['Web build cache.','Cache de compilation web.','Caché de compilación web.','网页构建缓存。'],
    ['Dart and Flutter tool cache.','Cache des outils Dart et Flutter.','Caché de herramientas Dart y Flutter.','Dart 和 Flutter 工具缓存。'],
    ['Gradle cache.','Cache Gradle.','Caché de Gradle.','Gradle 缓存。'],
    ['.NET or C++ build output.','Compilation .NET ou C++.','Compilación .NET o C++.','.NET 或 C++ 构建产物。'],
    ['CocoaPods packages. Reinstalled with pod install.','Paquets CocoaPods. Réinstallés avec pod install.','Paquetes CocoaPods. Se reinstalan con pod install.','CocoaPods 依赖包，可用 pod install 重新安装。'],
    ['Python cache.','Cache Python.','Caché de Python.','Python 缓存。'],
    ['Test cache.','Cache de tests.','Caché de pruebas.','测试缓存。'],
    ['Xcode build cache.','Cache de compilation Xcode.','Caché de compilación de Xcode.','Xcode 构建缓存。'],
    ['Claude Code debug logs.','Journaux de débogage Claude Code.','Registros de depuración de Claude Code.','Claude Code 调试日志。'],
    ['Claude Code shell snapshots.','Instantanés de terminal Claude Code.','Instantáneas de terminal de Claude Code.','Claude Code 终端快照。'],
    ['Claude Code pasted-text cache.','Cache des textes collés Claude Code.','Caché de texto pegado de Claude Code.','Claude Code 粘贴文本缓存。'],
    ['Claude Code telemetry cache.','Cache de télémétrie Claude Code.','Caché de telemetría de Claude Code.','Claude Code 遥测缓存。'],
    ['Claude Code copies of files before edits.','Copies de fichiers avant modification (Claude Code).','Copias de archivos antes de editar (Claude Code).','Claude Code 编辑前的文件副本。'],
    ['Claude Code conversation history and project memory.','Historique et mémoire de projet Claude Code.','Historial y memoria de proyectos de Claude Code.','Claude Code 对话历史和项目记忆。'],
    ['Codex logs.','Journaux Codex.','Registros de Codex.','Codex 日志。'],
    ['Codex temporary files.','Fichiers temporaires Codex.','Archivos temporales de Codex.','Codex 临时文件。'],
    ['Codex conversation history.','Historique des conversations Codex.','Historial de conversaciones de Codex.','Codex 对话历史。'],
    ['Python virtual environment. Recreated with pip install.','Environnement virtuel Python. Recréé avec pip install.','Entorno virtual de Python. Se recrea con pip install.','Python 虚拟环境，可用 pip install 重建。'],
    ['Folder view cache made by the system.','Cache d’affichage créé par le système.','Caché de vista creada por el sistema.','系统生成的文件夹视图缓存。'],
    ['A download that stopped more than a week ago.','Un téléchargement arrêté depuis plus d’une semaine.','Una descarga detenida hace más de una semana.','停止超过一周的下载。'],
    ['Temporary working files of an AI coding tool.','Fichiers de travail temporaires d’un outil d’IA.','Archivos temporales de una herramienta de IA.','AI 编程工具的临时工作文件。'],
    ['This list is out of date. Look again before removing anything.','Cette liste n’est plus à jour. Relancez l’analyse avant de supprimer.','Esta lista está desactualizada. Analice de nuevo antes de quitar nada.','此列表已过期，请重新查看后再删除。'],
    ['Temporary files not used for a day or more.','Fichiers temporaires inutilisés depuis un jour ou plus.','Archivos temporales sin usar desde hace un día o más.','一天以上未使用的临时文件。'],
    ['Removing…','Suppression en cours…','Quitando…','正在删除…'],
    ['Moving to the Recycle Bin…','Déplacement vers la corbeille…','Moviendo a la papelera…','正在移到回收站…'],
    ['You can keep using Clustriva. Minimize this window and the progress follows you.','Vous pouvez continuer à utiliser Clustriva. Réduisez cette fenêtre, la progression vous suit.','Puede seguir usando Clustriva. Minimice esta ventana y el progreso le acompaña.','您可以继续使用 Clustriva。最小化此窗口，进度会跟随显示。'],
    ['Minimize','Réduire','Minimizar','最小化'],
    ['Stop','Arrêter','Detener','停止'],
    ['Stopping after this item…','Arrêt après cet élément…','Deteniendo tras este elemento…','处理完当前项目后停止…'],
    ['Close','Fermer','Cerrar','关闭'],
    ['Dismiss','Masquer','Descartar','关闭提示'],
    ['{done} of {total} files','{done} sur {total} fichiers','{done} de {total} archivos','{done} / {total} 个文件'],
    ['Finished','Terminé','Terminado','已完成'],
    ['Stopped','Arrêté','Detenido','已停止'],
    ['It stopped early. What was already removed stays removed, and the rest was not touched.','L’opération s’est arrêtée avant la fin. Ce qui est supprimé le reste, le reste n’a pas été touché.','Se detuvo antes de terminar. Lo ya quitado sigue quitado y lo demás no se tocó.','已提前停止。已删除的不会恢复，其余内容未改动。'],
    ['These could not be removed','Ceux-ci n’ont pas pu être supprimés','No se pudieron quitar','以下项目无法删除'],
    ['Removing {percent}%','Suppression {percent} %','Quitando {percent} %','正在删除 {percent}%'],
    ['Show progress','Voir la progression','Ver progreso','查看进度'],
    ['View','Voir','Ver','查看'],
    ['The removal could not finish.','La suppression n’a pas pu se terminer.','No se pudo terminar la eliminación.','删除未能完成。'],
    ['1 file set aside.','1 fichier mis de côté.','1 archivo apartado.','已移开 1 个文件。'],
    ['1 file restored.','1 fichier restauré.','1 archivo restaurado.','已恢复 1 个文件。'],
    ['Kept in the holding folder: {folder}','Conservés dans le dossier d’attente : {folder}','Guardados en la carpeta de espera: {folder}','保存在暂存文件夹：{folder}'],
    ['Undo puts them back. To free the space for good, empty the holding folder in Free up space.','« Annuler » les remet en place. Pour libérer la place, videz le dossier d’attente dans « Libérer de l’espace ».','«Deshacer» los devuelve. Para liberar el espacio, vacíe la carpeta de espera en «Liberar espacio».','撤销会将它们放回原处。要彻底释放空间，请在“释放空间”中清空暂存文件夹。'],
    ['Drop a folder to scan it','Déposez un dossier pour l’analyser','Suelte una carpeta para analizarla','拖入文件夹即可扫描'],
    ['Nothing is changed until you confirm.','Rien n’est modifié avant votre confirmation.','No se cambia nada hasta que confirme.','在你确认之前不会更改任何内容。'],
    ['What should Clustriva do with this folder?','Que faire avec ce dossier ?','¿Qué hacer con esta carpeta?','要如何处理这个文件夹？'],
    ['Tidy it','Le ranger','Ordenarla','整理它'],
    ['Find duplicate files','Trouver les doublons','Buscar duplicados','查找重复文件'],
    ['Find similar photos','Trouver les photos similaires','Buscar fotos similares','查找相似照片'],
    ['Find similar videos','Trouver les vidéos similaires','Buscar vídeos similares','查找相似视频'],
    ['See what takes space','Voir ce qui prend de la place','Ver qué ocupa espacio','查看占用空间的内容'],
    ['That is not a folder. Drop a folder, or use Choose a folder.','Ce n’est pas un dossier. Déposez un dossier ou utilisez « Choisir un dossier ».','Eso no es una carpeta. Suelte una carpeta o use «Elegir una carpeta».','这不是文件夹。请拖入文件夹，或使用“选择文件夹”。'],
    ['Go to Free up space','Aller à Libérer de l’espace','Ir a Liberar espacio','前往释放空间']
  ];
  /* end translations */
  TABLE.forEach(([en,fr,es,zh])=>{A.translations[en]=A.translations[en]||{fr,es,zh}});

  const T=(text,vars)=>vars?A.kv(text,vars):A.tr(text);
  const E=A.esc;
  const size=A.size;
  const number=value=>Number(value||0).toLocaleString(A.state.lang==='zh'?'zh-CN':A.state.lang);
  const name=path=>String(path).split(/[\\/]/).filter(Boolean).pop()||path;
  const icon=(key,px)=>A.icon(key,px);
  const button=(label,act,options={})=>`<button type="button" class="btn ${options.style||''}" data-feat="${act}" ${options.disabled?'disabled':''}>${options.icon?icon(options.icon,16):''}<span>${E(label)}</span></button>`;
  const segmented=(label,act,current,choices)=>`<div class="seg" role="radiogroup" aria-label="${E(label)}">${choices.map(([value,text])=>`<button type="button" role="radio" aria-checked="${current===value}" aria-pressed="${current===value}" data-feat="${act}:${value}">${E(text)}</button>`).join('')}</div>`;
  const tick=(on,act,label,disabled)=>`<button type="button" class="ft-tick" role="checkbox" aria-checked="${on}" data-feat="${act}" ${disabled?'disabled':''} aria-label="${E(label)}"><span class="ft-box">${icon('check',14)}</span></button>`;
  // A message the user can close: the X is always there, so a banner never gets stuck on screen.
  const banner=(tone,owner,key,html,role='status',extra='')=>`<div class="callout ${tone} ft-pop" role="${role}">${icon(tone==='success'?'check':'info')}<div class="grow stack-8">${html}</div>${extra}<button type="button" class="ft-x" data-feat="dismiss:${owner}:${key}" aria-label="${E(T('Dismiss'))}">${icon('x',16)}</button></div>`;
  const RISK={low:['Safe','success'],medium:['Check first','warn'],high:['Careful','danger'],blocked:['Do not delete','']};
  const riskPill=risk=>{const [label,tone]=RISK[risk]||RISK.medium;return `<span class="pill ${tone}">${E(T(label))}</span>`};

  // ---------------------------------------------------------------- free up space
  const S={status:'idle',seen:0,report:null,holding:null,chosen:new Set(),mode:'recycle',filter:'all',list:'folders',busy:false,notice:'',error:'',loaded:false,limit:60};

  function paint(view,build){
    if(A.state.view!==view)return;
    const root=document.getElementById('ft-root');
    if(!root)return;
    const focused=root.contains(document.activeElement)?document.activeElement.dataset.feat:null;
    root.outerHTML=A.markup(build());
    if(focused)document.querySelector(`#ft-root [data-feat="${CSS.escape(focused)}"]`)?.focus({preventScroll:true});
  }
  const paintSpace=()=>paint('space',spaceView);

  async function loadSpace(){
    try{
      const [status,holding]=await Promise.all([A.api('/api/cleanup'),A.api('/api/holding')]);
      S.holding=holding;adopt(status);
      if(status.status==='scanning')poll();
    }catch(error){S.error=error.message}
    paintSpace();
  }
  function adopt(status){
    S.status=status.status;S.seen=status.seen||0;
    if(status.report&&status.report!==S.report){
      const fresh=!S.report||S.report.created!==status.report.created;
      S.report=status.report;
      if(fresh){S.chosen=new Set(S.report.items.filter(i=>i.risk==='low'&&!i.in_use).map(i=>i.id));S.limit=60}
    }
    if(status.status==='failed')S.error=status.error||T('The scan could not finish.');
  }
  let polling=false;
  async function poll(){
    if(polling)return;
    polling=true;
    try{
      while(S.status==='scanning'){
        await new Promise(done=>setTimeout(done,500));
        adopt(await A.api('/api/cleanup'));
        const counter=document.getElementById('ft-seen');
        if(S.status==='scanning'&&counter)counter.textContent=T('{count} files checked',{count:number(S.seen)});
        else paintSpace();
      }
    }catch(error){S.error=error.message;paintSpace()}
    finally{polling=false}
  }
  async function startScan(root){
    S.error='';S.notice='';S.report=null;S.chosen=new Set();
    try{await A.api('/api/cleanup/scan',root?{root}:{});S.status='scanning';S.seen=0;paintSpace();poll()}
    catch(error){S.error=error.message;paintSpace()}
  }

  function diskCard(){
    const disk=S.report?.disk;
    const used=disk?Math.round(disk.used/disk.total*100):0;
    return `<section class="card ft-disk">
      ${disk?`<div class="stat"><div class="grow stack-8"><span class="big-num num" data-count="${disk.free}">${size(disk.free)}</span><span class="muted">${E(T('Free'))} · ${E(T('of {total}',{total:size(disk.total)}))}</span></div></div>
        <div class="ft-meter" role="img" aria-label="${E(T('Used'))} ${used}%"><span style="--w:${used}%"></span></div>`:
      `<div class="stack-8"><h2 class="h3">${E(T('Bring back room on your disk'))}</h2><p class="muted">${E(T('See what takes space, then remove only what you choose.'))}</p></div>`}
      ${S.status==='scanning'?`<div class="row gap-16 ft-working" role="status"><span class="ft-spinner" aria-hidden="true"></span><div class="grow stack-8"><b>${E(T('Looking around. Nothing is changed.'))}</b><span class="small muted num" id="ft-seen">${E(T('{count} files checked',{count:number(S.seen)}))}</span></div>${button(T('Cancel'),'cancel')}</div>`:
      `<div class="actions">${button(T('Look at my disk'),'scan',{style:disk?'':'primary lg',icon:'search'})}${button(T('Look at another folder'),'pick',{style:'ghost',icon:'folder'})}</div>`}
    </section>`;
  }
  function holdingCard(){
    const held=S.holding;
    if(!held)return '';
    return `<section class="card"><div class="row gap-16 wrap"><div class="icon-box accent">${icon('box')}</div>
      <div class="grow stack-8"><b>${E(T('Files Clustriva set aside'))}</b><span class="small muted">${E(held.files?T('{files} files, {size}. Emptying frees the space and ends Undo for them.',{files:number(held.files),size:size(held.bytes)}):T('Nothing is being kept aside.'))}</span></div>
      ${held.files?button(T('Empty'),'empty',{disabled:S.busy}):''}</div></section>`;
  }
  const visibleItems=()=>(S.report?.items||[]).filter(i=>S.filter==='all'||i.category===S.filter);
  function suggestions(){
    if(!S.report)return '';
    const items=visibleItems();
    const chosen=S.report.items.filter(i=>S.chosen.has(i.id));
    const total=chosen.reduce((sum,i)=>sum+i.size,0);
    return `<section class="section"><h2 class="h2">${E(T('Suggestions'))}</h2><div class="card">
      <div class="row between wrap gap-16">${segmented(T('Suggestions'),'filter',S.filter,[['all',T('All')],['build',T('Build folders')],['junk',T('Junk')],['ai',T('AI tool leftovers')]])}
        <div class="actions">${button(T('Select safe ones'),'safe',{style:'ghost sm'})}${button(T('Clear selection'),'none',{style:'ghost sm',disabled:!S.chosen.size})}</div></div>
      ${items.length?`<ul class="ft-list">${items.slice(0,S.limit).map((item,index)=>`<li class="ft-row" data-item="${item.id}" style="--i:${Math.min(index,12)}">
        ${tick(S.chosen.has(item.id),'item:'+item.id,item.path)}
        <div class="grow ft-text"><b title="${E(item.path)}">${E(name(item.path))}</b><span class="ft-path" title="${E(item.path)}">${E(item.path)}</span><span class="small muted">${E(T(item.reason))}</span></div>
        <div class="ft-side"><span class="num ft-size">${size(item.size)}</span>${riskPill(item.risk)}${item.in_use?`<span class="pill warn">${E(T('Used recently'))}</span>`:''}</div></li>`).join('')}</ul>
        ${items.length>S.limit?button(`+ ${number(items.length-S.limit)}`,'more',{style:'ghost sm'}):''}`:`<p class="muted">${E(T('Nothing to suggest here.'))}</p>`}
      <div class="ft-bar"><span class="num">${E(T('{count} chosen, {size}',{count:number(chosen.length),size:size(total)}))}</span>
        <div class="actions">${segmented(T('How to remove'),'mode',S.mode,[['recycle',T('Move to Recycle Bin')],['permanent',T('Delete permanently')]])}${button(T('Remove'),'remove',{style:'primary',disabled:!chosen.length||S.busy})}</div></div>
    </div></section>`;
  }
  // Split a rectangle in two halves of roughly equal weight, recursively: a small, readable treemap.
  function treemap(parts,x,y,w,h,out){
    if(parts.length===1){out.push({...parts[0],x,y,w,h});return out}
    const total=parts.reduce((sum,p)=>sum+p.size,0);
    let running=0,cut=0;
    while(cut<parts.length-1&&running+parts[cut].size<=total/2){running+=parts[cut].size;cut++}
    if(!cut){running=parts[0].size;cut=1}
    const share=running/total;
    if(w>=h){treemap(parts.slice(0,cut),x,y,w*share,h,out);treemap(parts.slice(cut),x+w*share,y,w*(1-share),h,out)}
    else{treemap(parts.slice(0,cut),x,y,w,h*share,out);treemap(parts.slice(cut),x,y+h*share,w,h*(1-share),out)}
    return out;
  }
  function map(){
    if(!S.report?.top_level?.length)return '';
    const all=S.report.top_level.filter(p=>p.size>0);
    if(!all.length)return '';
    const parts=all.slice(0,10);
    const rest=all.slice(10).reduce((sum,p)=>sum+p.size,0);
    if(rest)parts.push({path:T('Everything else'),size:rest,risk:'medium'});
    const tiles=treemap(parts,0,0,100,100,[]);
    const rows=S.list==='folders'?S.report.biggest_folders:S.report.biggest_files;
    const top=rows[0]?.size||1;
    return `<section class="section"><h2 class="h2">${E(T('Where the space goes'))}</h2><div class="card">
      <div class="ft-map">${tiles.map((tile,index)=>`<div class="ft-tile risk-${tile.risk}" style="left:${tile.x}%;top:${tile.y}%;width:${tile.w}%;height:${tile.h}%;--i:${index}" title="${E(tile.path)} · ${size(tile.size)}">${tile.w>11&&tile.h>14?`<b>${E(name(tile.path))}</b><span class="num">${size(tile.size)}</span>`:''}</div>`).join('')}</div>
      <div class="row gap-8 wrap">${['low','medium','high','blocked'].map(riskPill).join('')}</div>
      ${segmented(T('Folders and files'),'list',S.list,[['folders',T('Biggest folders')],['files',T('Biggest files')]])}
      <ul class="ft-list">${rows.slice(0,12).map(row=>`<li class="ft-row"><div class="grow ft-text"><b>${E(name(row.path))}</b><span class="ft-path" title="${E(row.path)}">${E(row.path)}</span><div class="ft-meter thin"><span style="--w:${Math.max(2,Math.round(row.size/top*100))}%"></span></div></div>
        <div class="ft-side"><span class="num ft-size">${size(row.size)}</span>${riskPill(row.risk)}</div></li>`).join('')}</ul>
    </div></section>`;
  }
  function spaceView(){
    return `<div class="page ft-page" id="ft-root"><header class="page-head"><div class="stack-8"><h1 tabindex="-1">${E(T('Free up space'))}</h1><p class="lead">${E(T('See what takes space, then remove only what you choose.'))}</p></div></header>
      ${S.error?banner('danger','S','error',E(A.tr(S.error)),'alert'):''}
      ${S.notice?banner('success','S','notice',E(S.notice)):''}
      ${diskCard()}${holdingCard()}${suggestions()}${map()}</div>`;
  }

  // One confirmation for the Recycle Bin, two for a permanent delete.
  async function confirmRemoval(mode,rows){
    const first=await A.confirm({title:T('Remove these items?'),rows,
      description:T(mode==='recycle'?'They go to the Recycle Bin, so you can still get them back until you empty it.':'They are deleted at once and cannot be brought back.'),
      confirmLabel:mode==='recycle'?T('Move to Recycle Bin'):T('Continue'),run:()=>true});
    if(!first)return false;
    if(mode==='recycle')return true;
    return Boolean(await A.confirm({title:T('Are you completely sure?'),description:T('This cannot be undone.'),rows,confirmLabel:T('Yes, delete forever'),run:()=>true}));
  }
  const phrase=(mode,count)=>(mode==='recycle'?'RECYCLE ':'DELETE FOREVER ')+count;
  const removedText=(mode,count,bytes)=>T(mode==='recycle'?'{count} moved to the Recycle Bin ({size}). Empty the bin to free the space.':'{count} removed, {size} freed.',{count:number(count),size:size(bytes)});

  async function removeChosen(){
    const items=S.report.items.filter(i=>S.chosen.has(i.id));
    const mode=S.mode;
    if(!items.length||!await confirmRemoval(mode,[[T('Items'),number(items.length)],[T('Size'),size(items.reduce((sum,i)=>sum+i.size,0))]]))return;
    S.error='';S.notice='';
    await startRemoval('/api/cleanup/delete',{items:items.map(i=>i.id),mode,confirmation:phrase(mode,items.length)});
  }
  async function emptyHolding(){
    const held=S.holding,mode=S.mode;
    if(!held?.files||!await confirmRemoval(mode,[[T('Items'),number(held.files)],[T('Size'),size(held.bytes)]]))return;
    S.error='';S.notice='';
    await startRemoval('/api/holding/empty',{jobs:held.jobs.map(j=>j.id),mode,confirmation:phrase(mode,held.files)});
  }

  // ---------------------------------------------------------------- removal progress, toasts
  // The removal runs on the server. This window only watches it: a focus dialog with a progress bar that can be
  // minimized to a toast, and a toast that brings the dialog back.
  const R={status:null,open:false,timer:0,closing:false,stopping:false};
  const layer=()=>{
    let el=document.getElementById('ft-layer');
    if(!el){el=document.createElement('div');el.id='ft-layer';el.innerHTML='<div id="ft-modal"></div><div id="ft-toasts" aria-live="polite"></div>';document.body.appendChild(el)}
    return el;
  };
  function toast(text,{tone='info',ms=6000,actions=[],key,body}={}){
    layer();
    const box=document.getElementById('ft-toasts');
    if(key)box.querySelector(`[data-toast="${key}"]`)?.remove();
    const el=document.createElement('div');
    el.className=`ft-toast ${tone}`;el.setAttribute('role',tone==='danger'?'alert':'status');
    if(key)el.dataset.toast=key;
    el.innerHTML=A.markup(`<span class="ft-toast-icon">${icon(tone==='danger'||tone==='info'?'info':'check',18)}</span><div class="grow ft-toast-body">${body||`<span>${E(text)}</span>`}${actions.length?`<div class="ft-toast-actions">${actions.map(([label],i)=>`<button type="button" class="btn sm" data-toast-act="${i}">${E(label)}</button>`).join('')}</div>`:''}</div><button type="button" class="ft-x" data-toast-x aria-label="${E(T('Dismiss'))}">${icon('x',16)}</button>`);
    actions.forEach(([,run],i)=>el.querySelector(`[data-toast-act="${i}"]`).addEventListener('click',()=>{run();closeToast(el)}));
    el.querySelector('[data-toast-x]').addEventListener('click',()=>closeToast(el));
    box.appendChild(el);
    if(ms)setTimeout(()=>closeToast(el),ms);
    return el;
  }
  function closeToast(el){
    if(!el||el.classList.contains('leaving'))return;
    el.classList.add('leaving');
    setTimeout(()=>el.remove(),260);
  }
  const percent=status=>status.total_files?Math.min(100,Math.floor(status.done_files/status.total_files*100)):(status.status==='done'?100:0);
  const removalTitle=status=>T(status.mode==='recycle'?'Moving to the Recycle Bin…':'Removing…');

  function modalHtml(status){
    const running=status.status==='running',pct=percent(status),result=status.result||{};
    const count=result.deleted??result.files??0,failed=result.failed||0,errors=result.errors||[];
    let title,inner;
    if(running){
      title=removalTitle(status);
      inner=`<p class="muted">${E(T('You can keep using Clustriva. Minimize this window and the progress follows you.'))}</p>
        <div class="stack-8"><div class="ft-meter big" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><span id="ft-rm-bar" style="--w:${pct}%"></span></div>
        <div class="ft-rm-meta small muted num"><span id="ft-rm-count">${E(T('{done} of {total} files',{done:number(status.done_files),total:number(status.total_files)}))}</span><b id="ft-rm-pct">${pct}%</b></div>
        <span class="ft-path" id="ft-rm-current" title="${E(status.current||'')}">${E(status.current?name(status.current):'')}</span></div>`;
    }else if(status.status==='failed'){
      title=T('The removal could not finish.');
      inner=`<p class="muted">${E(A.tr(status.error||''))}</p>`;
    }else{
      title=T(result.stopped?'Stopped':'Finished');
      inner=`<div class="callout ${failed?'warn':'success'}">${icon(failed?'info':'check')}<div class="grow">${E(removedText(status.mode,count,result.bytes||0))}${failed?' '+E(T('{count} could not be removed.',{count:number(failed)})):''}</div></div>
        ${result.stopped?`<p class="muted">${E(T('It stopped early. What was already removed stays removed, and the rest was not touched.'))}</p>`:''}
        ${errors.length?`<div class="stack-8"><b>${E(T('These could not be removed'))}</b><ul class="ft-errors">${errors.slice(0,5).map(e=>`<li><span class="ft-path" title="${E(e.path)}">${E(name(e.path))}</span><span class="small">${E(e.error)}</span></li>`).join('')}</ul></div>`:''}`;
    }
    const actions=running
      ?`${button(R.stopping?T('Stopping after this item…'):T('Stop'),'rm-stop',{disabled:R.stopping})}${button(T('Minimize'),'rm-min',{style:'primary'})}`
      :button(T('Close'),'rm-close',{style:'primary'});
    return A.markup(`<div class="ft-scrim"><div class="ft-dialog" role="dialog" aria-modal="true" aria-labelledby="ft-rm-title"><h2 class="h2" id="ft-rm-title">${E(title)}</h2>${inner}<div class="ft-end">${actions}</div></div></div>`);
  }
  function renderRemoval(){
    layer();
    const status=R.status,modal=document.getElementById('ft-modal');
    if(!status||status.status==='idle'){modal.innerHTML='';return}
    if(R.open){
      const dialog=modal.querySelector('.ft-dialog');
      if(dialog&&status.status==='running'&&modal.dataset.state==='running'){          // keep the dialog; only move the bar
        const pct=percent(status);
        document.getElementById('ft-rm-bar')?.style.setProperty('--w',pct+'%');
        modal.querySelector('[role=progressbar]')?.setAttribute('aria-valuenow',pct);
        const countEl=document.getElementById('ft-rm-count'),pctEl=document.getElementById('ft-rm-pct'),cur=document.getElementById('ft-rm-current');
        if(countEl)countEl.textContent=T('{done} of {total} files',{done:number(status.done_files),total:number(status.total_files)});
        if(pctEl)pctEl.textContent=pct+'%';
        if(cur){cur.textContent=status.current?name(status.current):'';cur.title=status.current||''}
      }else{
        modal.dataset.state=status.status;modal.innerHTML=modalHtml(status);
        modal.querySelector('.ft-dialog button:last-child')?.focus({preventScroll:true});
      }
    }else{modal.innerHTML='';modal.dataset.state=''}
    // The toast that stands in for the dialog while it is minimized
    const box=document.getElementById('ft-toasts');
    const mini=box.querySelector('[data-toast="removal"]');
    if(!R.open&&status.status==='running'){
      const pct=percent(status);
      if(mini){mini.querySelector('.ft-mini-pct').textContent=T('Removing {percent}%',{percent:pct});mini.querySelector('.ft-meter span').style.setProperty('--w',pct+'%')}
      else{
        const el=toast('',{tone:'info',ms:0,key:'removal',body:`<button type="button" class="ft-mini" data-feat="rm-open" aria-label="${E(T('Show progress'))}"><b class="ft-mini-pct">${E(T('Removing {percent}%',{percent:pct}))}</b><div class="ft-meter thin"><span style="--w:${pct}%"></span></div></button>`});
        el.querySelector('[data-toast-x]')?.remove();
      }
    }else if(mini)closeToast(mini);
  }
  async function pollRemoval(){
    clearTimeout(R.timer);
    let status;
    try{status=await A.api('/api/removal')}catch{R.timer=setTimeout(pollRemoval,1000);return}
    const wasRunning=R.status?.status==='running';
    R.status=status;
    renderRemoval();
    if(status.status==='running'){R.timer=setTimeout(pollRemoval,350);return}
    if(wasRunning||status.status==='done')await removalFinished(status);
  }
  async function removalFinished(status){
    R.stopping=false;S.busy=false;
    try{
      if(status.kind==='cleanup'){const fresh=await A.api('/api/cleanup');if(fresh.report){S.report=fresh.report;S.chosen=new Set([...S.chosen].filter(id=>fresh.report.items.some(i=>i.id===id)))}}
      S.holding=await A.api('/api/holding');
    }catch{}
    A.refreshHistory?.();paintSpace();
    if(!R.open&&status.status!=='idle'){
      const result=status.result||{};
      toast(status.status==='failed'?T('The removal could not finish.'):removedText(status.mode,result.deleted??result.files??0,result.bytes||0),
        {tone:status.status==='failed'||result.failed?'danger':'success',ms:0,key:'removal',actions:[[T('View'),()=>{R.open=true;renderRemoval()}]]});
    }
  }
  async function startRemoval(route,body){
    S.busy=true;paintSpace();
    try{await A.api(route,body)}
    catch(error){S.busy=false;S.error=error.message;paintSpace();return}
    R.open=true;R.stopping=false;R.status={status:'running',mode:body.mode,done_files:0,total_files:0,current:''};
    document.getElementById('ft-modal')?.removeAttribute('data-state');
    renderRemoval();pollRemoval();
  }
  async function closeRemoval(){
    R.open=false;R.status=null;
    document.querySelector('#ft-toasts [data-toast="removal"]')&&closeToast(document.querySelector('#ft-toasts [data-toast="removal"]'));
    renderRemoval();
    try{await A.api('/api/removal/dismiss',{})}catch{}
  }
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&R.open&&R.status?.status==='running'){R.open=false;renderRemoval()}
  });

  // ---------------------------------------------------------------- similar videos
  const V={job:null,groups:null,picks:new Map(),keep:new Map(),notice:'',error:'',undo:null,where:'',busy:false,typed:''};
  const paintVideos=()=>paint('similarvideos',videosView);
  const duration=seconds=>{const s=Math.round(seconds);return Math.floor(s/60)+':'+String(s%60).padStart(2,'0')};
  const TIER={best:'Best copy',exact:'Identical copy',near_identical:'Near identical',likely_variant:'Likely the same'};
  const keeperOf=group=>{const chosen=V.keep.get(group.id);if(chosen!=null&&group.files[chosen]?.present)return chosen;return Math.max(0,group.files.findIndex(f=>f.present))}; // best first
  const movable=group=>group.files.filter(f=>f.present).length>1;
  const toSetAside=()=>[...(V.groups?.items||[])].filter(g=>V.picks.has(g.id)&&movable(g)).reduce((sum,g)=>sum+g.files.filter(f=>f.present).length-1,0);

  async function loadVideos(){
    const {job}=await A.api('/api/jobs/'+encodeURIComponent(V.job.id));
    V.job=job;
    if(['completed','quarantined','restored'].includes(job.status))V.groups=await A.api('/api/videos?job='+job.id+'&limit=50');
  }
  async function openVideos(job){
    V.job=job;V.groups=null;V.picks=new Map();V.keep=new Map();V.notice='';V.error='';V.undo=null;
    A.navigate('similarvideos');
    try{
      await loadVideos();paintVideos();
      while(V.job.id===job.id&&['queued','running','paused'].includes(V.job.status)){
        await new Promise(done=>setTimeout(done,700));
        await loadVideos();
        const counter=document.getElementById('ft-videos-seen');
        if(['queued','running'].includes(V.job.status)&&counter)counter.textContent=T('{count} files checked',{count:number(V.job.scanned)});
        else paintVideos();
      }
      if(V.job.id===job.id&&V.job.status==='completed'&&V.groups&&!V.groups.total)toast(T('No similar videos found.'),{tone:'info',ms:5000,key:'novideos'});
    }catch(error){V.error=error.message;paintVideos()}
  }
  async function scanVideos(source){
    try{const {job}=await A.api('/api/scan-videos',{source});A.refreshHistory?.();await openVideos(job)}
    catch(error){V.error=error.message;paintVideos()}
  }
  function videoPicker(){
    const folders=(A.engine.folders||[]).filter(f=>['Videos','Movies','Downloads'].includes(f.name));
    return `<section class="card"><div class="stack-8"><h2 class="h3">${E(T('Which videos should Clustriva compare?'))}</h2><p class="muted">${E(T('It compares sample frames and exact copies. Nothing moves unless you tick a group.'))}</p></div>
      <div class="actions">${button(T('Choose a folder'),'vpick',{style:'primary lg',icon:'folder'})}${folders.map(f=>`<button type="button" class="chip" data-feat="vquick:${E(f.name)}">${icon('folder',16)}${E(A.tr(f.name))}</button>`).join('')}</div></section>`;
  }
  function videoGroups(){
    const job=V.job,result=V.groups;
    if(!result.total)return '';                                   // the "none found" message is a toast, see openVideos
    const count=toSetAside();
    return `<section class="card"><div class="stack-8"><h2 class="h2">${E(result.total===1?T('1 group of similar videos'):T('{count} groups of similar videos',{count:number(result.total)}))}</h2>${job.review?`<p class="small muted">${E(T('{count} files could not be read as video.',{count:number(job.review)}))}</p>`:''}</div>
      <div class="actions">${button(T('Set aside {count} files',{count:number(count)}),'vaside',{style:'primary lg',disabled:!count||V.busy})}</div></section>
      ${result.items.map((group,g)=>{const keep=keeperOf(group);return `<section class="card ft-row-in" style="--i:${Math.min(g,8)}">
        <div class="row gap-8">${tick(V.picks.has(group.id),'vgroup:'+group.id,T('Set aside the others'),!movable(group))}<b>${E(T(movable(group)?'Set aside the others':'Already set aside'))}</b></div>
        <ul class="ft-list">${group.files.map((file,index)=>`<li class="ft-row"><div class="icon-box">${icon('film')}</div><div class="grow ft-text"><b title="${E(file.path)}">${E(name(file.path))}</b>
            <span class="small muted num">${file.width} × ${file.height} · ${duration(file.duration)} · ${size(file.size_bytes)} · ${E(T(TIER[file.tier]||'Likely the same'))}</span></div>
          <div class="ft-side">${!file.present?`<span class="pill">${E(T('Already set aside'))}</span>`:index===keep?`<span class="pill success">${E(T('Will keep'))}</span>`:button(T('Keep this one'),`vkeep:${group.id}:${index}`,{style:'sm'})}</div></li>`).join('')}</ul></section>`}).join('')}`;
  }
  function videosView(){
    const job=V.job;
    const working=job&&['queued','running','paused'].includes(job.status);
    const ffmpeg=A.engine.tools?.ffmpeg!==false&&A.engine.tools?.ffprobe!==false;
    return `<div class="page ft-page" id="ft-root"><header class="page-head"><div class="stack-8"><h1 tabindex="-1">${E(T('Similar videos'))}</h1><p class="lead">${E(T('The same footage at another size or quality.'))}</p></div></header>
      ${V.error?banner('danger','V','error',E(A.tr(V.error)),'alert'):''}
      ${V.notice?banner('success','V','notice',`<b>${E(V.notice)}</b>${V.where?`<span class="small">${E(T('Kept in the holding folder: {folder}',{folder:V.where}))}</span><span class="small muted">${E(T('Undo puts them back. To free the space for good, empty the holding folder in Free up space.'))}</span>`:''}`,'status',
        `<div class="ft-banner-acts">${V.undo?button(T('Undo'),'vundo',{style:'sm',icon:'undo'}):''}${V.where?button(T('Go to Free up space'),'vspace',{style:'sm'}):''}</div>`):''}
      ${!ffmpeg?`<div class="callout warn">${icon('info')}<div class="grow">${E(T('Video comparison needs FFmpeg. Install it from Settings.'))}</div></div>`:''}
      ${working?`<section class="card"><div class="row gap-16" role="status"><span class="ft-spinner" aria-hidden="true"></span><div class="grow stack-8"><b>${E(T('Comparing videos. This can take a while.'))}</b><span class="small muted num" id="ft-videos-seen">${E(T('{count} files checked',{count:number(job.scanned)}))}</span></div>${button(T('Cancel'),'vcancel')}</div></section>`:''}
      ${job?.status==='failed'?`<div class="callout danger" role="alert">${icon('info')}<div class="grow">${E(T('The scan could not finish.'))} ${E(job.error||'')}</div></div>`:''}
      ${V.groups?videoGroups():''}${!working&&ffmpeg?videoPicker():''}</div>`;
  }
  async function videoSetAside(){
    const count=toSetAside();
    if(!count)return;
    const choices=Object.fromEntries(V.groups.items.filter(g=>V.picks.has(g.id)&&movable(g)).map(g=>[String(g.id),keeperOf(g)]));
    const ok=await A.confirm({title:T('Set aside similar videos?'),description:T('The video you keep stays in place. The others go to a holding folder and can be restored.'),
      rows:[[T('Items'),number(count)]],confirmLabel:T('Set aside'),run:()=>true});
    if(!ok)return;
    V.busy=true;V.error='';paintVideos();
    try{
      const {result}=await A.api('/api/set-aside-similar',{job:V.job.id,confirmation:'SET ASIDE '+V.job.id,choices});
      V.notice=result.quarantined===1?T('1 file set aside.'):T('{count} files set aside.',{count:number(result.quarantined)});
      V.undo=result.quarantined?V.job.id:null;V.picks=new Map();V.where='';
      try{if(result.quarantined)V.where=(await A.api('/api/holding')).folder||''}catch{}
      await loadVideos();A.refreshHistory?.();
    }catch(error){V.error=error.message}
    V.busy=false;paintVideos();
  }
  async function videoUndo(){
    const job=V.undo;
    if(!job)return;
    try{
      const {result}=await A.api('/api/restore',{job,confirmation:'RESTORE '+job});
      V.notice=result.restored===1?T('1 file restored.'):T('{count} files restored.',{count:number(result.restored)});V.undo=null;V.where='';
      await loadVideos();A.refreshHistory?.();
    }catch(error){V.error=error.message}
    paintVideos();
  }

  // ---------------------------------------------------------------- events
  const toggle=(set,key)=>set.has(key)?set.delete(key):set.add(key);
  document.addEventListener('click',async event=>{
    const target=event.target.closest('[data-feat]');
    if(!target||target.disabled)return;
    const [act,a,b]=target.dataset.feat.split(':');
    if(act==='scan')startScan();
    else if(act==='pick'){const {folder}=await A.api('/api/pick-folder',{});if(folder)startScan(folder)}
    else if(act==='cancel'){await A.api('/api/cleanup/cancel',{})}
    else if(act==='filter'){S.filter=a;S.limit=60;paintSpace()}
    else if(act==='list'){S.list=a;paintSpace()}
    else if(act==='mode'){S.mode=a;paintSpace()}
    else if(act==='more'){S.limit+=60;paintSpace()}
    else if(act==='item'){toggle(S.chosen,a);paintSpace()}
    else if(act==='safe'){S.chosen=new Set(visibleItems().filter(i=>i.risk==='low'&&!i.in_use).map(i=>i.id));paintSpace()}
    else if(act==='none'){S.chosen=new Set();paintSpace()}
    else if(act==='remove')removeChosen();
    else if(act==='empty')emptyHolding();
    else if(act==='vpick'){const {folder}=await A.api('/api/pick-folder',{});if(folder)scanVideos(folder)}
    else if(act==='vquick'){const found=(A.engine.folders||[]).find(f=>f.name===a);if(found)scanVideos(found.path)}
    else if(act==='vcancel'){await A.api('/api/command',{job:V.job.id,action:'cancel'})}
    else if(act==='vgroup'){const id=Number(a);V.picks.has(id)?V.picks.delete(id):V.picks.set(id,true);paintVideos()}
    else if(act==='vkeep'){V.keep.set(Number(a),Number(b));paintVideos()}
    else if(act==='vaside')videoSetAside();
    else if(act==='vundo')videoUndo();
    else if(act==='vspace')A.navigate('space');
    else if(act==='dismiss'){
      const store=a==='S'?S:V;
      store[b]='';if(b==='notice'&&a==='V'){store.undo=null;store.where=''}
      a==='S'?paintSpace():paintVideos();
    }
    else if(act==='rm-min'){R.open=false;renderRemoval()}
    else if(act==='rm-open'){R.open=true;renderRemoval()}
    else if(act==='rm-close')closeRemoval();
    else if(act==='rm-stop'){R.stopping=true;renderRemoval();modalRefresh();await A.api('/api/removal/cancel',{})}
  });
  function modalRefresh(){const modal=document.getElementById('ft-modal');if(modal&&R.status){modal.dataset.state='';renderRemoval()}}

  // ---------------------------------------------------------------- registration and motion
  A.icons.disk=A.icons.disk||'M5 5h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zM3 13h18M7 16h.01';
  A.routes.splice(A.routes.findIndex(r=>r[0]==='jobs'),0,['similarvideos','Similar videos','film'],['space','Free up space','disk']);
  A.views.space=()=>{if(A.engine.connected&&!S.loaded){S.loaded=true;setTimeout(()=>{loadSpace();S.loaded=false},0)}return spaceView()};
  A.views.similarvideos=()=>videosView();
  F.openJob=job=>{if(job.kind==='videos')openVideos(job)};


  // ---------------------------------------------------------------- drop a folder anywhere on the window
  const DROP_KIND={organize:'organize',groups:'dupes',photos:'images',music:'audio',videos:'video'};
  const D={depth:0,sequence:0};
  const hasFiles=e=>{const t=e.dataTransfer&&e.dataTransfer.types;return !!t&&Array.from(t).includes('Files')};
  const inZone=e=>!!(e.target&&e.target.closest&&e.target.closest('[data-cl-folder-drop]'));
  function veil(on){
    const old=document.getElementById('ft-drop');
    if(!on){old&&old.remove();return}
    if(old)return;
    layer();
    const box=document.createElement('div');
    box.id='ft-drop';box.setAttribute('aria-hidden','true');
    box.innerHTML=A.markup(`<div class="ft-drop-card">${icon('folder',32)}<b>${E(T('Drop a folder to scan it'))}</b><span class="muted small">${E(T('Nothing is changed until you confirm.'))}</span></div>`);
    document.getElementById('ft-layer').appendChild(box);
  }
  function closePick(){document.getElementById('ft-pick')?.remove()}
  function pickAction(folder){
    closePick();layer();
    const name=folder.replace(/[\\/]+$/,'').split(/[\\/]/).pop()||folder;
    const options=[['Tidy it','organize','layers'],['Find duplicate files','dupes','copy'],['Find similar photos','images','image'],['Find similar videos','videos','film'],['See what takes space','space','disk']];
    const box=document.createElement('div');
    box.id='ft-pick';box.className='ft-scrim';
    box.innerHTML=A.markup(`<div class="ft-dialog" role="dialog" aria-modal="true" aria-labelledby="ft-pick-h"><div class="stack-8"><h2 class="h3" id="ft-pick-h">${E(T('What should Clustriva do with this folder?'))}</h2><b class="ft-pick-name">${E(name)}</b><span class="ft-path ft-wrap">${E(folder)}</span></div><div class="ft-choices">${options.map(([label,key,ic])=>`<button type="button" class="btn" data-pick="${key}">${icon(ic,16)}<span>${E(T(label))}</span></button>`).join('')}</div><span class="muted small">${E(T('Nothing is changed until you confirm.'))}</span><div class="ft-end"><button type="button" class="btn ghost" data-pick="">${E(T('Cancel'))}</button></div></div>`);
    box.addEventListener('click',event=>{
      const target=event.target.closest('[data-pick]');
      if(!target&&event.target!==box)return;
      closePick();
      const key=target&&target.dataset.pick;
      if(key)runDrop(key,folder);
    });
    document.getElementById('ft-layer').appendChild(box);
    box.querySelector('[data-pick]').focus();
  }
  function runDrop(key,folder){
    if(key==='videos'){A.navigate('similarvideos');scanVideos(folder)}
    else if(key==='space'){A.navigate('space');startScan(folder)}
    else A.scanFolder(key,folder);
  }
  function routeDrop(folder,view){
    if(view==='similarvideos')runDrop('videos',folder);
    else if(view==='space')runDrop('space',folder);
    else if(DROP_KIND[view]&&A.scanFolder)runDrop(DROP_KIND[view],folder);
    else pickAction(folder);
  }
  // A browser never says where a dropped folder lives, only its name and contents; the app looks for the one match.
  window.clustrivaLocateDrop=event=>{
    const item=event.dataTransfer&&event.dataTransfer.items&&event.dataTransfer.items[0];
    const entry=item&&item.webkitGetAsEntry?item.webkitGetAsEntry():null;
    if(!entry||!entry.isDirectory)return Promise.resolve('');
    return (async()=>{
      const names=await new Promise(done=>{
        const reader=entry.createReader(),all=[];
        (function next(){reader.readEntries(batch=>{if(!batch.length)return done(all);batch.forEach(x=>all.push(x.name));next()},()=>done(null))})();
      });
      if(!names)return '';
      try{const reply=await A.api('/api/locate-folder',{name:entry.name,children:names.slice(0,200)});return reply.folder||''}
      catch(_){return ''}
    })();
  };
  document.addEventListener('dragenter',e=>{if(!hasFiles(e)||inZone(e))return;e.preventDefault();D.depth+=1;veil(true)});
  document.addEventListener('dragover',e=>{if(!hasFiles(e))return;e.preventDefault();if(e.dataTransfer)e.dataTransfer.dropEffect='copy'});
  document.addEventListener('dragleave',e=>{if(!D.depth)return;D.depth=Math.max(0,D.depth-1);if(!D.depth)veil(false)});
  document.addEventListener('drop',async e=>{
    if(!hasFiles(e))return;
    e.preventDefault();
    D.depth=0;veil(false);
    const sequence=++D.sequence,view=A.state.view,revision=A.navigationRevision;
    if(inZone(e))return; // the folder chooser card handles its own drops
    const located=window.clustrivaLocateDrop(e);
    let reply=null;
    try{reply=await window.ClustrivaFolderDrop.defaultNativeResolver(e.timeStamp)}catch(_){reply=null}
    let folder=reply&&reply.authenticated===true&&typeof reply.folder==='string'?reply.folder:'';
    if(!folder){try{folder=await located}catch(_){folder=''}}
    if(sequence!==D.sequence||revision!==A.navigationRevision)return;
    if(folder)routeDrop(folder,view);
    else toast(T('That is not a folder. Drop a folder, or use Choose a folder.'),{tone:'danger',key:'drop'});
  });
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&document.getElementById('ft-pick')){e.preventDefault();closePick()}});


  // ---------------------------------------------------------------- collapsible menu and click feedback
  const root=document.documentElement;
  try{if(localStorage.getItem('clustriva-side')==='collapsed')root.dataset.side='collapsed'}catch(_){}
  document.addEventListener('click',e=>{
    const toggle=e.target.closest&&e.target.closest('[data-side-toggle]');
    if(toggle){
      const closed=root.dataset.side!=='collapsed';
      if(closed)root.dataset.side='collapsed';else delete root.dataset.side;
      document.querySelectorAll('[data-side-toggle]').forEach(b=>b.setAttribute('aria-expanded',String(!closed)));
      try{localStorage.setItem('clustriva-side',closed?'collapsed':'open')}catch(_){}
      return;
    }
    // Every button answers a click: a short pulse, so the user always sees that it registered.
    const btn=e.target.closest&&e.target.closest('button,.btn,.mq-btn,.chip,.mq-chip,[role="button"],[data-nav]');
    if(!btn||btn.disabled||btn.hasAttribute('data-no-pulse')||btn.matches('[role="combobox"],[aria-haspopup],.select-trigger,.mq-select-trigger'))return; // pop-up triggers keep still: their menu is placed against their exact box
    btn.classList.remove('ft-pulse');
    void btn.offsetWidth;
    btn.classList.add('ft-pulse');
    setTimeout(()=>btn.classList.remove('ft-pulse'),450);
  },true);

  // Animate a screen only when the user arrives on it, not on every refresh.
  const view=document.getElementById('view');
  let shown=null,timer=0;
  if(view)new MutationObserver(()=>{
    if(A.state.view===shown)return;
    shown=A.state.view;
    view.classList.add('ft-enter');
    clearTimeout(timer);
    timer=setTimeout(()=>view.classList.remove('ft-enter'),700);
  }).observe(view,{childList:true});
})();
