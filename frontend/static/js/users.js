(() => {
    const {$,api,ready,notice,node,status,roleNames,deny,busy}=Library
    const form=$("usersFilters"),list=$("usersBody")
    let timer,controller
    function labelCell(cell, title) {
        const label = node("span",title,"table-cell-label")
        label.setAttribute("aria-hidden","true")
        cell.prepend(label)
    }
    function row(user){
        const tr=node("tr"),identity=node("td"),name=node("strong",user.full_name),email=node("span",user.email+" · №"+user.id,"muted")
        identity.append(name,email)
        const role=node("td"),select=node("select")
        select.setAttribute("aria-label",`Роль: ${user.full_name}`)
        for(const [key,label] of Object.entries(roleNames)){const opt=node("option",label);opt.value=key;opt.selected=key===user.role;select.append(opt)}
        role.append(select)
        const state=node("td");state.append(status(user.is_active?"Активен":"Заблокирован",user.is_active?"good":"bad"))
        const controls=node("td"), actions=node("div",undefined,"actions"), save=node("button","Сохранить роль","button button--quiet"), toggle=node("button",user.is_active?"Заблокировать":"Разблокировать",user.is_active?"button button--danger":"button button--primary")
        save.type=toggle.type="button";save.disabled=true
        select.addEventListener("change",()=>{save.disabled=select.value===user.role})
        save.addEventListener("click",async()=>{
            if(!confirm(`Изменить роль ${user.full_name} на «${roleNames[select.value]}»?`))return
            await busy(save,async()=>{try{await api(`/api/users/${user.id}/role`,{method:"PATCH",body:{role:select.value}});await load();notice($("usersMessage"),"Роль изменена.");const me=await api("/api/auth/me");if(me.role!=="admin")location.assign("/")}catch(error){notice($("usersMessage"),error.message,true)}})
        })
        toggle.addEventListener("click",async()=>{
            if(!confirm(`${toggle.textContent} аккаунт ${user.full_name}?`))return
            await busy(toggle,async()=>{try{await api(`/api/users/${user.id}/active`,{method:"PATCH",body:{is_active:!user.is_active}});await load();notice($("usersMessage"),"Статус изменён.")}catch(error){notice($("usersMessage"),error.message,true)}})
        })
        actions.append(save,toggle);controls.append(actions)
        labelCell(role,"Роль");labelCell(state,"Статус");labelCell(controls,"Действия")
        tr.append(identity,role,state,controls);return tr
    }
    async function load(){
        clearTimeout(timer);controller?.abort();controller=new AbortController();const signal=controller.signal
        const params=new URLSearchParams()
        for(const [id,key] of Object.entries({usersSearch:"query",usersRole:"role",usersStatus:"is_active"})){if($(id).value)params.set(key,$(id).value)}
        notice($("usersMessage"),"Загрузка пользователей…")
        try{
            const users=await api("/api/users?"+params,{signal})
            if(signal.aborted)return
            $("usersCount").textContent=users.length;$("usersActive").textContent=users.filter(u=>u.is_active).length;$("usersBlocked").textContent=users.filter(u=>!u.is_active).length
            list.replaceChildren(...users.map(row))
            notice($("usersMessage"),users.length?"":"По заданным фильтрам пользователи не найдены.")
        }catch(error){if(!signal.aborted){list.replaceChildren();notice($("usersMessage"),error.message,true);if([401,403].includes(error.status)){$("usersPanel").hidden=true;deny($("usersMessage"),error.status===403)}}}
    }
    form.addEventListener("submit",e=>{e.preventDefault();load()})
    form.addEventListener("reset",()=>setTimeout(load,0))
    $("usersSearch").addEventListener("input",()=>{clearTimeout(timer);controller?.abort();timer=setTimeout(load,300)})
    $("usersRole").addEventListener("change",load);$("usersStatus").addEventListener("change",load)
    ;(async()=>{const user=await ready;if(user?.role!=="admin"){deny($("usersMessage"),user);return}$("usersPanel").hidden=false;await load()})()
})()
