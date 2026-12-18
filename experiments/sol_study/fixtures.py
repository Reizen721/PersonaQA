"""Provision isolated account/work-item sets in the actual native applications."""
from uuid import uuid4
from threading import Lock
from .services import RUNTIME,read,req,basic

ROLES=("O","A","B")
MARKERS={"O":"owner","A":"worker","B":"reviewer"}
WORK=("primary","secondary")
GITEA_SETUP_LOCK=Lock()

class Fixture:
    def __init__(self,app,case,*,suffix=None,base=None):
        self.app=app
        self.case=case
        self.token=suffix or uuid4().hex[:12]
        self.base=base or read(RUNTIME/"local-private.json")[app]["url"]
        self.users={}
        self.work={}
        self.owner_admin=read(RUNTIME/"local-private.json")["gitea"]["admin_password"] if app=="gitea" else None
        self.apiroot=self.base+"/api/v1"
        if app=="gitea":
            with GITEA_SETUP_LOCK:self.setup()
        else:self.setup()

    def api(self,path,method="GET",data=None,role="O",expected=(200,201,204)):
        return req(self.apiroot+path,method,data,self.users[role]["auth"],set(expected))

    def setup(self):
        for role in ROLES:
            name=f"qa{self.token}{role.lower()}"
            password="QaLocal-"+uuid4().hex+"!"
            email=name+"@example.invalid"
            if self.app=="gitea":
                _,obj=req(self.apiroot+"/admin/users","POST",dict(username=name,email=email,password=password,
                          must_change_password=False,send_notify=False),basic("localadmin",self.owner_admin),{201})
                auth=basic(name,password)
                user_id=obj["id"]
            else:
                _,obj=req(self.apiroot+"/register","POST",dict(username=name,email=email,password=password),expected={200,201})
                _,login=req(self.apiroot+"/login","POST",dict(username=name,password=password),expected={200})
                auth="Bearer "+login["token"]
                user_id=obj["id"]
            self.users[role]={"id":user_id,"name":name,"password":password,"auth":auth}
        if self.app=="gitea":
            self.gitea()
        else:
            self.vikunja()

    def gitea(self):
        username=self.users["O"]["name"]
        repo="qa-work-"+self.token
        self.api("/user/repos","POST",dict(name=repo,private=True,auto_init=True,description="Local collaboration exercise"))
        self.repo=f"/repos/{username}/{repo}"
        self.project_url=f"/{username}/{repo}"
        for role in ("A","B"):
            perm="read" if role=="B" and self.case.get("readonly") else "write"
            self.api(self.repo+"/collaborators/"+self.users[role]["name"],"PUT",dict(permission=perm))
        self.labels={}
        for value,color in (("urgent","d73a4a"),("verified","0e8a16"),("blocked","fbca04")):
            _,label=self.api(self.repo+"/labels","POST",dict(name=value,color=color))
            self.labels[value]=label["id"]
        for i,name in enumerate(WORK):
            _,issue=self.api(self.repo+"/issues","POST",dict(title=f"{name.capitalize()} work item",body=self.case.get("bodies",{}).get(name,"Fictional project work item."),
                           closed=bool(name in self.case.get("closed",[])),
                           assignees=[self.users[r]["name"] for r in self.case.get("initial_assignees",{}).get(name,[])],
                           labels=[self.labels[x] for x in self.case.get("initial_labels",{}).get(name,[])]))
            self.work[name]={"id":issue["number"],"url":self.project_url+"/issues/"+str(issue["number"])}

    def vikunja(self):
        _,project=self.api("/projects","PUT",dict(title="Local work "+self.token,description="Local collaboration exercise"))
        self.project_id=project["id"]
        self.project_url=f"/projects/{self.project_id}/"
        for role in ("A","B"):
            perm=0 if role=="B" and self.case.get("readonly") else 1
            self.api(f"/projects/{self.project_id}/users","PUT",dict(username=self.users[role]["name"],permission=perm))
        for i,name in enumerate(WORK):
            _,task=self.api(f"/projects/{self.project_id}/tasks","PUT",dict(title=f"{name.capitalize()} work item",
                            description=self.case.get("bodies",{}).get(name,"Fictional project work item."),
                            done=bool(name in self.case.get("closed",[])),priority=self.case.get("initial_priority",{}).get(name,0)))
            tid=task["id"]
            for role in self.case.get("initial_assignees",{}).get(name,[]):
                self.api(f"/tasks/{tid}/assignees","PUT",dict(user_id=self.users[role]["id"]))
            self.work[name]={"id":tid,"url":f"/tasks/{tid}"}

    def inspect(self):
        """Independent API readback. Never supplied to decision agents as a hidden oracle."""
        states={}
        for name,item in self.work.items():
            if self.app=="gitea":
                _,x=self.api(self.repo+"/issues/"+str(item["id"]))
                _,cs=self.api(self.repo+"/issues/"+str(item["id"])+"/comments")
                states[name]={"title":x["title"],"closed":x["state"]=="closed",
                  "assignees":sorted(y["login"] for y in (x.get("assignees") or [])),
                  "labels":sorted(y["name"] for y in (x.get("labels") or [])),
                  "comments":[{"role":self.role(c["user"]["login"]),"text":c["body"]} for c in cs if c.get("user")]}
            else:
                _,x=self.api("/tasks/"+str(item["id"]))
                _,cs=self.api("/tasks/"+str(item["id"])+"/comments")
                states[name]={"title":x["title"],"closed":bool(x["done"]),
                   "assignees":sorted(y["username"] for y in (x.get("assignees") or [])),
                   "priority":x.get("priority",0),"comments":[{"role":self.role(c["author"]["username"]),"text":c["comment"]} for c in (cs or []) if c.get("author")]}
            states[name]["assignees"]=[self.role(u) for u in states[name]["assignees"]]
        return states

    def role(self,name):
        return next((r for r,v in self.users.items() if v["name"]==name),"unknown")
