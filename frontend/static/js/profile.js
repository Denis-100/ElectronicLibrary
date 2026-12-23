(() => {
    const {$,api,ready,notice,node,status,initials,roleNames,busy} = Library
    let user
    const time = value => new Date(value).toLocaleString("ru-RU",{timeZone:"Europe/Moscow",dateStyle:"medium",timeStyle:"short"})
    const labels = {active:"Действует",completed:"Выдано",cancelled:"Отменён",expired:"Истёк"}
    function record(item, detail, badge, action) {
        const el=node("article",undefined,"record"), text=node("div")
        text.append(node("h3",item.title),node("p",item.author),node("p",detail))
        const actions=node("div",undefined,"actions");actions.append(badge)
        if(action)actions.append(action)
        el.dataset.timestamp=Date.parse(item.returned_at||item.issued_at||item.created_at)
        el.append(text,actions);return el
    }
    function empty(el,text){el.append(node("p",text,"muted"))}
    const expanded=new Set()
    function compact(list){
        const records=Array.from(list.children).sort((a,b)=>b.dataset.timestamp-a.dataset.timestamp)
        list.replaceChildren(...records)
        if(records.length<=3)return
        const toggle=node("button","","button button--quiet")
        toggle.type="button"
        toggle.setAttribute("aria-controls",list.id)
        function render(){
            const open=expanded.has(list.id)
            records.slice(3).forEach(item=>item.hidden=!open)
            toggle.textContent=open?"Свернуть":"Показать ещё "+(records.length-3)
            toggle.setAttribute("aria-expanded",String(open))
        }
        toggle.onclick=()=>{
            if(expanded.has(list.id))expanded.delete(list.id)
            else expanded.add(list.id)
            render()
            toggle.scrollIntoView({block:"nearest"})
        }
        list.append(toggle)
        render()
    }
    async function loadHistory() {
        const containers=["activeReservations","activeLoans","history"].map($)
        notice($("historyMessage"),"Загрузка истории…")
        try{
            const [reservations,loans]=await Promise.all([api("/api/me/reservations"),api("/api/me/loans")])
            containers.forEach(el=>el.replaceChildren())
            const active=reservations.filter(r=>r.status==="active"), issued=loans.filter(l=>!l.returned_at)
            $("activeCount").textContent=active.length;$("loanCount").textContent=issued.length;$("returnedCount").textContent=loans.length-issued.length
            for(const r of reservations){
                let button
                if(r.status==="active"&&user.role==="reader"){
                    button=node("button","Отменить резерв","button button--danger")
                    button.type="button"
                    button.addEventListener("click",async()=>{
                        if(!confirm(`Отменить резерв книги «${r.title}»?`))return
                        await busy(button,async()=>{
                            try{await api(`/api/me/reservations/${r.id}/cancel`,{method:"POST"});await loadHistory();notice($("historyMessage"),"Резерв отменён. Книга снова доступна.")}
                            catch(error){await loadHistory();notice($("historyMessage"),error.message,true)}
                        })
                    })
                }
                const target=r.status==="active"?$("activeReservations"):$("history")
                target.append(record(r,`Резерв №${r.id} · до ${time(r.expires_at)}`,status(labels[r.status]||r.status,r.status==="active"?"good":""),button))
            }
            for(const l of loans){
                const target=l.returned_at?$("history"):$("activeLoans")
                let renew
                if(!l.returned_at&&!l.renewed&&!l.overdue_days&&user.role==="reader"){
                    renew=node("button","Продлить на 14 дней","button button--quiet")
                    renew.onclick=()=>busy(renew,async()=>{
                        if(!confirm("Продлить выдачу один раз на 14 дней?"))return
                        try{
                            await api("/api/library/renew/"+l.id,{method:"POST"})
                            await loadHistory()
                            window.dispatchEvent(new Event("library:notification"))
                        }catch(e){notice($("historyMessage"),e.message,true)}
                    })
                }
                target.append(record(l,`Выдача №${l.id} · срок возврата ${l.due_date}${l.returned_at?" · возвращена "+time(l.returned_at):""}`,status(l.returned_at?"Возвращена":l.overdue_days?`Просрочка: ${l.overdue_days} дн.`:"На руках",!l.returned_at&&l.overdue_days?"bad":l.returned_at?"":"good"),renew))
            }
            containers.forEach(compact)
            if(!active.length)empty($("activeReservations"),"Активных резервов нет. Зарезервируйте доступную книгу в каталоге.")
            if(!issued.length)empty($("activeLoans"),"Сейчас у вас нет книг на руках.")
            if(!reservations.some(r=>r.status!=="active")&&!loans.some(l=>l.returned_at))empty($("history"),"История пока пуста.")
            notice($("historyMessage"))
        }catch(error){containers.forEach(el=>el.replaceChildren());notice($("historyMessage"),error.message,true)}
    }
    function setUser(data) {
        user=data
        $("profileName").textContent=data.full_name
        $("profileRole").textContent=roleNames[data.role]
        $("profileAvatar").textContent=initials(data.full_name)
        $("accountName").textContent=data.full_name
        $("accountAvatar").textContent=initials(data.full_name)
        const form=$("profileForm");form.elements.full_name.value=data.full_name;form.elements.email.value=data.email;form.elements.current_password.value=""
    }
    $("profileForm").addEventListener("submit",async e=>{
        e.preventDefault();const form=e.currentTarget,button=form.querySelector("button[type=submit]")
        await busy(button,async()=>{try{const data=Object.fromEntries(new FormData(form));data.current_password=data.current_password||null;setUser(await api("/api/auth/me",{method:"PUT",body:data}));notice($("profileMessage"),"Изменения сохранены.")}
        catch(error){notice($("profileMessage"),error.message,true)}})
    })
    $("passwordForm").addEventListener("submit",async e=>{
        e.preventDefault();const form=e.currentTarget, data=Object.fromEntries(new FormData(form))
        if(data.new_password!==data.confirm_password){notice($("profileMessage"),"Пароли не совпадают.",true);return}
        await busy(form.querySelector("button[type=submit]"),async()=>{try{
            await api("/api/auth/change-password",{method:"POST",body:{current_password:data.current_password,new_password:data.new_password}})
            form.reset();$("profileContent").hidden=true;$("profileGuest").hidden=false
            $("accountStatus").hidden=true;$("signOut").hidden=true;$("signIn").hidden=false
            document.querySelectorAll("[data-member],[data-staff],[data-admin]").forEach(el=>el.hidden=true)
            notice($("shellMessage"),"Пароль изменён. Войдите с новым паролем.")
        }catch(error){notice($("profileMessage"),error.message,true)}})
    })
    ;(async()=>{user=await ready;if(!user){$("profileGuest").hidden=false;return}setUser(user);$("profileContent").hidden=false;await loadHistory()})()
})()
