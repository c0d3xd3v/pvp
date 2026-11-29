#include "Utils.hpp"

#include <pybind11/pybind11.h>
#include <pybind11/pybind11.h>
#include <pybind11/eigen.h>
#include <pybind11/functional.h>
#include <pybind11/stl.h>
#include <optional>
#include <pybind11/iostream.h>

namespace py = pybind11;

#include "FloatTetwildWrapper.h"

PYBIND11_MODULE(pyFloatTetwildWrapper, m)
{
    // Expose Cancelled as a dedicated Python exception so the controller
    // can distinguish user-triggered abort from a genuine meshing failure.
    static py::exception<FTetWildWrapper::Cancelled> cancelled_exc(m, "Cancelled");

    py::register_exception_translator([](std::exception_ptr p) {
        try { if (p) std::rethrow_exception(p); }
        catch (const FTetWildWrapper::Cancelled& e) {
            cancelled_exc(e.what());
        }
    });

    py::class_<FTetWildWrapper>(m, "FTetWildWrapper")
            .def(py::init<
                     double, double, double>(),
                     py::arg("stop_energy") = 10,
                     py::arg("ideal_edge_length_rel") = 0.05,
                     py::arg("eps_rel") = 0.001
                )
            .def(
                "loadMeshGeometry", [](FTetWildWrapper &t, const Eigen::MatrixXd &V, const Eigen::MatrixXi &F,
                                       std::optional<Eigen::VectorXi> tags)
                {
                    t.loadMeshGeometry(V, F, tags ? *tags : Eigen::VectorXi());
                },
                "set mesh; tags: optional int per triangle (>= 1 to find them again "
                "with getTaggedFaces, 0 = no tag)",
                py::arg("V"), py::arg("F"), py::arg("tags") = py::none(),
                py::call_guard<py::gil_scoped_release>())
            .def("setSizingField", &FTetWildWrapper::setSizingField,
                 "Background tet mesh (V n x 3, T m x 4) with the target edge length "
                 "per vertex, in input coordinates. Call before loadMeshGeometry.",
                 py::arg("V"), py::arg("T"), py::arg("values"))
            .def("setDisableFiltering", &FTetWildWrapper::setDisableFiltering,
                 "Keep the tets outside the input surface.", py::arg("disable"))
            .def("setSkipSimplify", &FTetWildWrapper::setSkipSimplify,
                 "Skip the input surface simplification.", py::arg("skip"))
            .def("setMaxIterations", &FTetWildWrapper::setMaxIterations,
                 "Iteration limit of the main optimization (default 80).", py::arg("max_its"))
            .def("setPostPasses", &FTetWildWrapper::setPostPasses,
                 "Collapse/swap/smooth passes over the kept tets after filtering "
                 "(boundary fixed); 0 = off.", py::arg("passes"))
            .def("getRunStats", [](const FTetWildWrapper &t)
                {
                    auto s = t.getRunStats();
                    py::dict d;
                    d["stop_reason"] = s.stop_reason;
                    d["iterations"] = s.iterations;
                    d["max_iterations"] = s.max_iterations;
                    d["stop_energy"] = s.stop_energy;
                    d["max_energy"] = s.max_energy;
                    d["kept_max_energy"] = s.kept_max_energy;
                    return d;
                },
                "How the last tetrahedralize went: stop_reason ('stop_energy', "
                "'stalled', 'max_its', 'stop_p'), iterations, max_iterations, "
                "stop_energy, max_energy (whole box), kept_max_energy (result).")
            .def("getTaggedFaces", &FTetWildWrapper::getTaggedFaces,
                 "Tracked input surface faces with this tag, as indices into the "
                 "nodes of the last getSurfaceIndices call.", py::arg("tag"),
                 py::call_guard<py::gil_scoped_release>())
            .def(
                "tetrahedralize", [](FTetWildWrapper &t)
                {
                    t.tetrahedralize();
                },
                "create tet mesh",
                py::call_guard<py::gil_scoped_release>())
            .def(
                "getSurfaceIndices", [](FTetWildWrapper &t)
                {
                    Eigen::MatrixXd nodes;
                    Eigen::MatrixXi tris;
                    Eigen::MatrixXi tets;
                    {
                        py::gil_scoped_release release;
                        t.getSurfaceIndices(tris, tets, nodes);
                    }
                    return py::make_tuple(tris, tets, nodes);
                },
                "get mesh")
                .def(
                    "save", [](FTetWildWrapper &t, const std::string &path)
                    {
                        t.save(path);
                    },
                    "save mesh", py::arg("path"),
                    py::call_guard<py::gil_scoped_release>())
                .def(
                    "setProgressCallback", [](FTetWildWrapper &t, py::object cb)
                    {
                        if (cb.is_none()) {
                            t.setProgressCallback(nullptr);
                            return;
                        }
                        // shared_ptr so the Python callable survives until
                        // the C++ std::function is destroyed; its destructor
                        // runs under the GIL via py::gil_scoped_acquire below.
                        auto holder = std::shared_ptr<py::object>(
                            new py::object(cb),
                            [](py::object* p) {
                                py::gil_scoped_acquire gil;
                                delete p;
                            });
                        t.setProgressCallback(
                            [holder](const std::string& stage, int it, int total,
                                     double max_energy, int v_num, int t_num)
                            {
                                // Called from a TBB worker without GIL.
                                py::gil_scoped_acquire gil;
                                try {
                                    (*holder)(stage, it, total, max_energy, v_num, t_num);
                                } catch (const py::error_already_set&) {
                                    // Progress reporting must not fail the mesh.
                                    // Cancellation is signalled via requestCancel(),
                                    // not by raising from this callback.
                                    PyErr_Clear();
                                }
                            });
                    },
                    "progress callback fn(stage: str, it: int, total: int, "
                    "max_energy: float, v_num: int, t_num: int). max_energy=NaN "
                    "and v_num=t_num=-1 outside the optimization loop.",
                    py::arg("callback"))
            .def(
                "requestCancel", [](FTetWildWrapper &t) { t.requestCancel(); },
                "Request cooperative cancellation. The next progress tick inside "
                "tetrahedralize() raises pyFloatTetwildWrapper.Cancelled. Safe "
                "to call from any thread.")
            ;
}
